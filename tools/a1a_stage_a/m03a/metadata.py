"""Pure metadata projection. UNKNOWN is explicit; no environment/native probes."""


def fixture_metadata(approval):
    inp = approval["input"]
    refs = [dict(role=role, path=inp[key + "_path"], sha256=inp[key + "_sha256"])
            for role, key in (("VIDEO", "video"), ("TIMESTAMP_MAPPING", "timestamps"), ("ROI", "roi"))]
    refs.append(dict(role="MEASUREMENT_CONFIG", path=approval["configuration_path"], sha256=approval["configuration_hash"]))
    for key, role in (("source_hashes", "SOURCE_CODE"), ("tool_hashes", "MEASUREMENT_TOOL")):
        refs.extend(dict(role=role, path=p, sha256=h) for p, h in sorted(approval[key].items()))
    return dict(fixture_id="sha256:" + inp["video_sha256"], fixture_type="VIDEO_WITH_SOURCE_PTS_MAPPING",
                source_sha256=inp["video_sha256"], source_reference=refs[0], source_origin="UNKNOWN",
                intended_use="M03-A unchanged Vision baseline only",
                excluded_uses=["deployment gate tuning", "held-out evaluation", "buffer measurement"],
                classification_verification_status="OWNER_DECLARED", verification_reference=None,
                review_status="UNKNOWN", review_reference=None,
                input_kind=inp["input_kind"], classification_source=inp["classification_source"],
                independent_content_classification="UNKNOWN", references=refs,
                pts_mapping=inp["pts_mapping"], history_policy=inp["history_policy"],
                first_frame=inp["first_frame"], last_frame_exclusive=inp["last_frame_exclusive"],
                human_identity_authentication="NOT_PROVIDED; local operational approval gate only")


def environment_metadata(observed, approval):
    names = ("windows_version", "windows_build", "cpu_model", "logical_processor_count", "physical_ram_bytes",
             "python_version", "package_versions", "process_architecture", "process_permissions",
             "opencv_version", "decoder_backend", "system_load")
    result = {k: observed.get(k, "UNKNOWN") for k in names}
    result.update(gc_policy=approval["gc_policy"], warmup_frames=approval["warmup_frames"],
                  warmup_policy="explicit first-frame count; emit boundaries; exclude from stable samples",
                  sampling=approval["sampling"], decoder_configuration="SEQUENTIAL_NO_RESAMPLING",
                  input_kind=approval["input"]["input_kind"], source_revision=approval["source_revision"],
                  observer_overhead="present; not subtracted", snapshot_status="NOT_EVALUATED",
                  snapshot_reason="Full tracemalloc snapshot memory is not bounded by the current export limit.")
    result['memory_accounting'] = accounting_metadata('DRIVER_PYTHON', approval['gc_policy'])
    return result


def accounting_metadata(source, gc_policy):
    """Narrow observed method, not a promise of complete allocation accounting."""
    return dict(accounting_method='TRACEMALLOC_SCALARS_AND_NAMED_ROOT_ARRAY_BACKING' if source == 'DRIVER_PYTHON' else 'WINDOWS_STABLE_HANDLE_PROCESS_COUNTERS',
                accounting_method_version='2', dedup_scope='named ndarray ultimate-owner roots per sample' if source == 'DRIVER_PYTHON' else 'NOT_APPLICABLE_PROCESS_AGGREGATE',
                shared_allocation_policy='one entry per ultimate backing owner; shared scopes listed' if source == 'DRIVER_PYTHON' else 'process counters include OS sharing; physical ownership UNKNOWN',
                ownership_scope='named roots only; not total heap' if source == 'DRIVER_PYTHON' else 'whole target process; not component ownership',
                native_coverage='individual NumPy/OpenCV/decoder/native allocator coverage UNKNOWN; process counters aggregate only',
                excluded_allocations='unreachable native attribution; general Python graph deep sizing; full allocation snapshots',
                serialization_copy_policy='temporary copies present in process/tracing windows; not separately attributed',
                allocator_status='UNKNOWN', gc_status='CONFIGURED_POLICY=' + gc_policy + '; RUNTIME_STATE=UNKNOWN',
                observer_status='UNKNOWN' if source == 'DRIVER_PYTHON' else 'ACTIVE',
                observer_overhead='present; not subtracted; external observer process excluded from target counters',
                uncertainty='UNKNOWN; no complete coverage or error bound established')
