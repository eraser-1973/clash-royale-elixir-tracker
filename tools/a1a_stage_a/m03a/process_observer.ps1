param(
    [ValidateSet('prepare', 'execute')][string]$Mode = 'prepare',
    [string]$ApprovalManifest,
    [string]$PythonExecutable,
    [int]$TargetPid,
    [long]$TargetStartTimeFileTime100ns,
    [string]$RunId
)
$ErrorActionPreference = 'Stop'
if ($Mode -eq 'prepare') {
    Write-Output 'PREPARATION_ONLY: no target lookup, sampling or output'
    exit 0
}
if (-not $ApprovalManifest -or -not $PythonExecutable -or $TargetPid -le 0 -or $TargetStartTimeFileTime100ns -le 0 -or -not $RunId) {
    throw 'Explicit future approval and PID/creation/run binding required'
}
$gateLines = & $PythonExecutable -B -m tools.a1a_stage_a.m03a.observer_gate --approval $ApprovalManifest --pid $TargetPid --start $TargetStartTimeFileTime100ns --run-id $RunId
if ($LASTEXITCODE -ne 0) { throw 'Observer authorization failed before process/native access' }
$gate = ($gateLines -join "`n") | ConvertFrom-Json
$identity = $gate.target_identity
$startUtc = [DateTime]::UtcNow.ToString('o')
$status = 'OBSERVER_INCOMPLETE'
$errorReason = $null
$sampleCount = [long]0
$firstTimestamp = $null
$lastTimestamp = $null
$lastSample = $null
$driverReference = $null
$readyByteCount = [long]0
$target = $null
$file = $null
$clock = [System.Diagnostics.Stopwatch]::StartNew()
$dataBudget = [long]$gate.observer_output_limit_bytes - [long]$gate.observer_terminal_reserve_bytes
$terminalPath = Join-Path $gate.output_directory 'observer_completion.json'
$samplePath = Join-Path $gate.output_directory 'observer_memory_samples.csv'
$readyPath = Join-Path $gate.output_directory 'observer_ready.json'
$readyStagingPath = Join-Path $gate.output_directory 'observer_ready.publishing.json'
if ([IO.File]::Exists($terminalPath) -or [IO.File]::Exists($samplePath) -or [IO.File]::Exists($readyPath) -or [IO.File]::Exists($readyStagingPath)) { throw 'Exclusive observer outputs already exist' }
function Reference($path) {
    $item=Get-Item -LiteralPath $path
    return [ordered]@{path=$item.FullName;sha256=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant();byte_size=$item.Length}
}
function LatestPhase {
    $p=Join-Path $gate.output_directory 'phase_events.jsonl'
    $s=[IO.File]::Open($p,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite)
    $reader=[IO.StreamReader]::new($s,[Text.Encoding]::UTF8)
    try {$content=$reader.ReadToEnd()} finally {$reader.Dispose()}
    $lines=$content.Split([char]10)
    $last=$null; $sequence=[long]0; $previous=[long]-1
    $previousPhase='START'; $previousRep=[long]0
    # A concurrently appended partial final line is not a published phase event.
    for ($i=0;$i -lt $lines.Length-1;$i++) {
        $e=$lines[$i]|ConvertFrom-Json
        if ($e.run_id -ne $RunId -or $e.approval_sha256 -ne $identity.approval_sha256 -or
            $e.event_sequence -ne $sequence -or $null -eq $e.monotonic_timestamp_ns -or
            [long]$e.monotonic_timestamp_ns -le $previous -or $null -eq $e.repetition_id -or
            [long]$e.repetition_id -lt 0 -or [long]$e.repetition_id -ge [long]$gate.repetition_count -or
            $e.phase -notin @('PRE_WARMUP','WARMUP_COMPLETED','STABLE_SAMPLING','REPETITION_RELEASED','WHOLE_RUN','POST_RELEASE_RETAINED')) {
            throw 'Invalid explicit phase evidence'
        }
        $allowed=@{
            START=@('PRE_WARMUP');PRE_WARMUP=@('WARMUP_COMPLETED');
            WARMUP_COMPLETED=@('STABLE_SAMPLING','REPETITION_RELEASED');
            STABLE_SAMPLING=@('STABLE_SAMPLING','REPETITION_RELEASED');
            REPETITION_RELEASED=@('POST_RELEASE_RETAINED');WHOLE_RUN=@()
        }
        $expectedRep=$previousRep
        if ($previousPhase -eq 'POST_RELEASE_RETAINED') {
            if ($previousRep -eq [long]$gate.repetition_count-1) {$next=@('WHOLE_RUN')}
            else {$next=@('PRE_WARMUP');$expectedRep++}
        } else {$next=$allowed[$previousPhase]}
        if ($e.phase -notin $next -or [long]$e.repetition_id -ne $expectedRep) {throw 'Illegal phase transition/repetition'}
        if ($e.phase -eq 'PRE_WARMUP' -and ($null -eq $e.source_timeline -or
            $e.source_timeline.virtual_clock_anchor_monotonic_ns -ne $e.monotonic_timestamp_ns -or
            $e.source_timeline.repetition_id -ne $e.repetition_id)) {throw 'Missing/mismatched source timeline'}
        $previousPhase=$e.phase; $previousRep=[long]$e.repetition_id
        $last=$e; $sequence++; $previous=[long]$e.monotonic_timestamp_ns
    }
    if ($null -eq $last) {throw 'No valid explicit phase event'}
    return $last
}
function CsvBytes($values) {
    $escaped = foreach ($v in $values) {
        $s = if ($null -eq $v) { '' } else { [Convert]::ToString($v, [Globalization.CultureInfo]::InvariantCulture) }
        '"' + $s.Replace('"', '""') + '"'
    }
    return [Text.UTF8Encoding]::new($false).GetBytes(($escaped -join ',') + "`n")
}
try {
    # Only one PID lookup. Opening Handle forces a stable OS process reference.
    # GetProcessById/Handle/StartTime errors are errors, never normal exit.
    $target = [Diagnostics.Process]::GetProcessById($TargetPid)
    $stableHandle = $target.Handle
    if ($target.StartTime.ToFileTimeUtc() -ne $TargetStartTimeFileTime100ns) {
        $status = 'IDENTITY_MISMATCH'
        throw 'Creation FILETIME mismatch'
    }
    if (-not ('A1aMemoryNative' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.ComponentModel;
public static class A1aMemoryNative {
    [StructLayout(LayoutKind.Sequential)]
    public struct Counts {
        public uint cb, faults;
        public UIntPtr peakWorking, working, peakPagedPool, pagedPool;
        public UIntPtr peakNonpagedPool, nonpagedPool, pagefile, peakPagefile, privateBytes;
    }
    [DllImport("psapi.dll", SetLastError=true)]
    private static extern bool GetProcessMemoryInfo(IntPtr handle, ref Counts counts, uint size);
    public static Counts Read(IntPtr stableHandle) {
        Counts c = new Counts();
        c.cb = (uint)Marshal.SizeOf(typeof(Counts));
        if (!GetProcessMemoryInfo(stableHandle, ref c, c.cb))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        return c;
    }
}
'@
    }
    $file = [IO.File]::Open($samplePath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::Read)
    $header = CsvBytes $gate.memory_columns
    if ($header.Length -gt $dataBudget) { $status='OUTPUT_LIMIT_REACHED'; throw 'CSV header exceeds data partition' }
    $file.Write($header,0,$header.Length)
    while ($true) {
        $elapsedNs = [decimal]$clock.ElapsedTicks * 1000000000 / [Diagnostics.Stopwatch]::Frequency
        if ($elapsedNs -ge [decimal]$gate.runtime_limit_ns) {
            $status='RUNTIME_LIMIT_REACHED'; $errorReason='Approved observer duration reached'; break
        }
        if ($target.HasExited) {
            $driverPath = Join-Path $gate.output_directory 'driver_completion.json'
            if ([IO.File]::Exists($driverPath)) {
                $driver = [IO.File]::ReadAllText($driverPath, [Text.Encoding]::UTF8) | ConvertFrom-Json
                $d = $driver.target_identity
                if ($sampleCount -gt 0 -and $driver.status -eq 'DRIVER_COMPLETE' -and
                    $driver.terminal_state -eq 'DRIVER_COMPLETE' -and $driver.run_id -eq $RunId -and
                    $driver.approval_sha256 -eq $identity.approval_sha256 -and
                    $driver.completion_reference -eq 'driver_completion.json' -and $d.pid -eq $identity.pid -and
                    $d.creation_filetime_100ns -eq $identity.creation_filetime_100ns -and
                    $d.approval_sha256 -eq $identity.approval_sha256 -and $d.run_id -eq $identity.run_id) {
                    $status='NORMAL_TARGET_EXIT'
                    $driverReference=Reference $driverPath
                } else { $status='OBSERVER_INCOMPLETE'; $errorReason='Driver completion/identity inconsistent' }
            } else { $status='OBSERVER_INCOMPLETE'; $errorReason='Driver completion missing at target exit' }
            break
        }
        # Native query uses the held handle, never a newly looked-up/reused PID.
        $reading = [A1aMemoryNative]::Read($stableHandle)
        if ($target.HasExited) { continue } # Do not publish a sample across exit.
        $phase=LatestPhase
        $stamp = [DateTime]::UtcNow.ToString('o')
        $row = @{}
        foreach ($column in $gate.memory_columns) { $row[$column] = $null }
        foreach ($property in $gate.base_sample.PSObject.Properties) { $row[$property.Name]=$property.Value }
        $row.record_sequence=$sampleCount; $row.measurement_id='M03-A'; $row.record_type='MEMORY_SAMPLE'
        $row.evidence_kind='BASELINE_ONLY'; $row.input_kind=$gate.input_kind
        $row.recognition_mode=$gate.recognition_mode; $row.run_id=$RunId
        $row.approval_sha256=$identity.approval_sha256; $row.sample_source='EXTERNAL_PROCESS'
        $row.observed_at_utc=$stamp; $row.observer_timestamp_ticks=[Diagnostics.Stopwatch]::GetTimestamp()
        $row.observer_timestamp_frequency=[Diagnostics.Stopwatch]::Frequency
        $row.observer_timestamp_clock='WINDOWS_QPC'
        # Decimal integer arithmetic avoids IEEE-754 loss of QPC precision.
        $row.observer_monotonic_ns=[long][Math]::Floor([decimal]$row.observer_timestamp_ticks * 1000000000 / [decimal]$row.observer_timestamp_frequency)
        $row.observer_monotonic_timestamp=$row.observer_monotonic_ns
        $row.observed_monotonic_ns=$row.observer_monotonic_ns
        $row.sample_sequence=$sampleCount; $row.sample_id="$($RunId):EXTERNAL_PROCESS:$($sampleCount)"
        $row.sample_time=$stamp; $row.phase=$phase.phase; $row.repetition=$phase.repetition_id
        $row.repetition_id=$phase.repetition_id; $row.phase_event_sequence=$phase.event_sequence
        $row.phase_event_monotonic_ns=$phase.monotonic_timestamp_ns
        $row.target_pid=$TargetPid; $row.target_creation_filetime_100ns=$TargetStartTimeFileTime100ns
        $row.process_working_set_bytes=$reading.working.ToUInt64()
        $row.process_private_memory_bytes=$reading.privateBytes.ToUInt64()
        $row.process_peak_working_set_bytes=$reading.peakWorking.ToUInt64()
        $row.source_references_json=$gate.source_references_json
        $row.coverage_json='{"scope":"stable-handle process metrics; lifetime peak; not Python/retained ownership","observer_overhead":"present, not subtracted"}'
        $missing=@{}
        foreach ($column in $gate.memory_columns) {
            if ($null -eq $row[$column] -and $column -ne 'missing_reasons_json') {
                $reason=$gate.missing_reason_policy.$column
                if (-not $reason) {throw "Required observer field missing: $column"}
                $missing[$column]=$reason
            }
        }
        $row.missing_reasons_json=$missing | ConvertTo-Json -Compress
        $values=foreach ($column in $gate.memory_columns) { $row[$column] }
        $encoded=CsvBytes $values
        if ($file.Length + $readyByteCount + $encoded.Length -gt $dataBudget) {
            $status='OUTPUT_LIMIT_REACHED'; $errorReason='Sample would exceed reserved data partition'; break
        }
        $file.Write($encoded,0,$encoded.Length); $file.Flush()
        $sampleCount++
        if ($null -eq $firstTimestamp) { $firstTimestamp=$stamp }
        $lastTimestamp=$stamp
        $lastSample=[ordered]@{record_sequence=[string]$row.record_sequence;sample_id=$row.sample_id;
            sample_time=$stamp;observer_monotonic_ns=[string]$row.observer_monotonic_ns;
            process_working_set_bytes=[string]$row.process_working_set_bytes;
            process_private_memory_bytes=[string]$row.process_private_memory_bytes;
            process_peak_working_set_bytes=[string]$row.process_peak_working_set_bytes}
        if ($row.process_private_memory_bytes -gt [long]$gate.private_memory_limit_bytes) {
            $status='OBSERVER_INCOMPLETE'; $errorReason='Approved private memory safety limit reached'; break
        }
        if ($sampleCount -eq 1) {
            $firstSample=[ordered]@{}
            foreach ($column in $gate.memory_columns) {
                $firstSample[$column]=[Convert]::ToString($row[$column],[Globalization.CultureInfo]::InvariantCulture)
            }
            $ready=[ordered]@{run_id=$RunId;approval_sha256=$identity.approval_sha256;
                target_pid=$TargetPid;target_creation_filetime_100ns=$TargetStartTimeFileTime100ns;
                observer_version=$gate.observer_version;observer_sha256=$gate.observer_sha256;
                sample_configuration_hash=$gate.sample_configuration_hash;
                first_sample_timestamp=$stamp;first_sample_sequence=[long]0;first_sample=$firstSample}
            $readyBytes=[Text.UTF8Encoding]::new($false).GetBytes(($ready|ConvertTo-Json -Compress)+"`n")
            if ($file.Length + $readyBytes.Length -gt $dataBudget) { $status='OUTPUT_LIMIT_REACHED';throw 'Ready exceeds data partition' }
            $readyFile=[IO.File]::Open($readyStagingPath,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write)
            try {$readyFile.Write($readyBytes,0,$readyBytes.Length)} finally {$readyFile.Dispose()}
            [IO.File]::Move($readyStagingPath,$readyPath)
            $readyByteCount=$readyBytes.Length
        }
        Start-Sleep -Milliseconds ([int]$gate.observer_interval_ms)
    }
} catch {
    if ($status -notin @('IDENTITY_MISMATCH','OUTPUT_LIMIT_REACHED','RUNTIME_LIMIT_REACHED')) { $status='OBSERVER_ERROR' }
    $errorReason=$_.Exception.ToString()
} finally {
    if ($null -ne $file) { $file.Dispose() }
    if ($null -ne $target) { $target.Dispose() }
    $clock.Stop()
    $terminal=[ordered]@{status=$status;terminal_state=$status;run_id=$RunId;
        approval_sha256=$identity.approval_sha256;completion_reference='observer_completion.json';
        driver_completion_reference=$driverReference;target_identity=$identity;sample_count=$sampleCount;
        observer_started_at=$startUtc;observer_ended_at=[DateTime]::UtcNow.ToString('o');
        first_sample_timestamp=$firstTimestamp;last_sample_timestamp=$lastTimestamp;
        last_successful_sample=$lastSample;error_reason=$errorReason}
    $bytes=[Text.UTF8Encoding]::new($false).GetBytes(($terminal|ConvertTo-Json -Depth 8 -Compress)+"`n")
    if ($bytes.Length -gt [long]$gate.observer_terminal_reserve_bytes) {
        throw 'OBSERVER_INCOMPLETE: terminal reserve insufficient; absent record must never mean COMPLETE'
    }
    $terminalFile=[IO.File]::Open($terminalPath,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write)
    try { $terminalFile.Write($bytes,0,$bytes.Length) } finally { $terminalFile.Dispose() }
}
if ($status -ne 'NORMAL_TARGET_EXIT') { exit 2 }
