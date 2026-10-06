# Eight-card template recognition

`manifest.example.yaml` is a schema example with placeholder IDs and hashes.
It does not select a real deck and has no accompanying game images. Replace
every placeholder hash with the SHA-256 of the encoded PNG bytes before use.
The synthetic unit fixtures test engineering behavior, not real-match accuracy.

## Manifest and input contract

- `schema_version` must be integer `1`; `config_version` must be nonempty.
- `canonical_size` contains integer `width` and `height`, each at least 8.
- `match_method` is `TM_CCOEFF_NORMED` (zero-mean normalized correlation,
  range -1 to 1) or `TM_CCORR_NORMED` (normalized correlation, range 0 to 1
  for the supported unsigned pixels). Higher scores are better.
- `cards` contains exactly eight enabled, unique, nonempty card IDs. Every
  row requires boolean `enabled`; disabled rows do not load assets or compete.
- Every enabled card has one or more templates. Each entry has a unique
  relative logical `.png` path and a lowercase 64-character `sha256`. Absolute
  paths, backslashes, drive prefixes, empty components and traversal are rejected.
- PNG bytes must decode to the declared canonical size, with uint8 grayscale
  or three-channel BGR pixels. Alpha and 16-bit images are rejected. Grayscale
  standard deviation below 8 rejects a low-quality template.

Templates and candidate patches use the same BGR-to-grayscale conversion and
canonical resize: area interpolation when either dimension is downsampled,
otherwise linear interpolation. Supply both in the same preprocessing space
(for example, patches extracted from the configured Plan4 preprocessed ROI).
The recognizer does not preprocess the entire frame, infer a profile, or run
event detection. It never mutates input pixels.

`TemplateRecognizer(manifest, assets, minimum_score=0.70, minimum_margin=0.08)`
accepts a plain manifest Mapping and a Mapping from logical path to encoded PNG
bytes. `TemplateRecognizer.load(manifest, asset_root, ...)` reads those logical
paths from a directory and applies the same verification. `load` rejects
symlinks in the asset root or descendant path and paths escaping the root;
missing files raise `FileNotFoundError`. The constructor reports missing,
hash-mismatched, unsupported or corrupt images with `ValueError`.

Thresholds must be finite: `0 <= minimum_score < 1` and
`0 <= minimum_margin < 2`. A normal recognition result ranks the eight
distinct card IDs by their maximum template score, with ID as the deterministic
tie-breaker. Top-2 is the next **card**, even if the winning card has multiple
high-scoring templates. Both score and margin gates are inclusive. Failing
either gate returns an unknown card and zero card confidence, retaining scores.

`RecognitionResult` is the existing immutable Vision DTO. `top_scores` holds
the per-card ranking, `top1_score` and `top2_score` are derived read-only
properties, and `margin` is top-1 minus top-2. `diagnostics["template_scores"]`
contains sorted `(card_id, logical_path, score)` triples.

A patch is unknown without matching if either original dimension is less than
`max(8, canonical_dimension // 2)` or its normalized grayscale quality ramp
`Q` rounds to zero (including standard deviation at most 8). Such results have an empty ranking, `None` top-score
properties and reason `insufficient_patch_quality`. Unsupported pixel inputs
raise `ValueError`; nonfinite matching scores produce an unknown result.

## Card confidence

This is a bounded recognition-quality score, not a calibrated probability or
an application acceptance decision. Define a piecewise linear ramp in integer
permyriad (Python `round`, ties to even):

```text
R(x; low, high) = 0                               if x <= low
                 10000                           if x >= high
                 round(10000*(x-low)/(high-low))  otherwise

S = R(top1_score; minimum_score, 1)
M = R(margin; minimum_margin, 2)
Q = R(normalized_gray_standard_deviation; 8, 32)

C = (5000*S + 3000*M + 2000*Q + 5000) // 10000  if both gates pass
    0                                           otherwise
```

`S`, `M`, `Q` and `C` are integers in `[0, 10000]`; the weighted sum uses only
integer arithmetic. Only at the DTO boundary is `C` converted to
`card_confidence = C / 10000`. Diagnostics preserve `Q` as
`patch_quality_permyriad`. A perfect score with margin 1 and standard deviation
32 gives `S=10000`, `M=4792`, `Q=10000`, `C=8438` under default gates. Margin
1.0 is a valid configured threshold: its upper ramp endpoint remains 2, so
the denominator stays positive throughout the allowed threshold range.

## Reuse Plan3 frozen resources

The existing `AssetStore` owns content-addressed publication and verified reads;
its physical filenames have **no** `.png` extension. Keep those files as stored.
An external composition caller maps a logical PNG name to bytes returned by
`read_verified`. Vision imports neither Persistence nor Domain.

The resource manifest can contain the template fields above alongside the
existing `assets` array. Each asset row retains all Plan3 reference fields and
adds `logical_path` and `role: template`. For example, external composition can
use this code with a valid template manifest, its encoded images, and the
already validated complete Plan3 config bodies:

```python
from dataclasses import asdict
from cr_elixir_tracker.persistence.assets import AssetReference, AssetStore
from cr_elixir_tracker.persistence.audit import FrozenConfigBundle, content_hash
from cr_elixir_tracker.vision.recognition import TemplateRecognizer

store = AssetStore(asset_root)
resources = {**template_manifest, "assets": []}
for logical_path, encoded_png in encoded_images.items():
    reference = store.put(encoded_png, "image/png")
    resources["assets"].append({
        **asdict(reference), "logical_path": logical_path, "role": "template",
    })

resource_hash = content_hash(resources)
bodies["vision"]["resource_manifest_ref"] = "sha256:" + resource_hash
bundle = FrozenConfigBundle(
    1, bodies, {name: content_hash(body) for name, body in bodies.items()},
    resources, resource_hash,
)

verified = {}
for entry in bundle.resource_manifest["assets"]:
    if entry.get("role") != "template":
        continue
    reference = AssetReference(
        entry["relative_path"], entry["sha256"],
        entry["byte_length"], entry["media_type"],
    )
    verified[entry["logical_path"]] = store.read_verified(reference)
recognizer = TemplateRecognizer(bundle.resource_manifest, verified)
```

This uses the existing frozen bundle and asset mechanisms; it adds no new
publisher. Keep configuration values in canonical bodies integer-valued
(for example, score and margin thresholds as permyriad), and pass their
explicit conversion to the constructor if changing its default gates. The
recognizer rechecks template SHA-256 and pixel validity even after a verified
store read. It snapshots decoded pixels, so later caller Mapping mutations do
not change recognition. Determinism tests cover repeated calls and input order
with a fixed OpenCV backend; scores near thresholds still need backend and
dataset validation before making real-game quality claims.
