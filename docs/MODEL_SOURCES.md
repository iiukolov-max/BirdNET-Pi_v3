# Model sources and attribution

BirdNET-Pi uses the [official BirdNET+ Global 12K 3.0.1 release](https://doi.org/10.5281/zenodo.24362980).
The Pi uses FP16 pruned TFLite and BirdNET+ Geomodel 3.0.5 FP32 TFLite.
Windows analysis uses the full FP16 ONNX version. Both acoustic exports use
the same 11,725-class label CSV.

The [Pi model manifest](../model/v3-manifest.json) and
[Windows model manifest](../pc_analysis/models-cuda.json) pin sizes and SHA-256
checksums. Setup downloads the original weights and label files separately.
The geomodel model and its CSV are extracted and verified from the official
archive. Coordinates and recording date are applied on the Pi. The geographic
and acoustic taxonomies are matched by BirdNET ID.

Lasseck, M., Eibl, M., Klinck, H., & Kahl, S. (2026). *BirdNET+ V3.0 model files*
(Version 3.0.1). Zenodo. [DOI 10.5281/zenodo.24362980](https://doi.org/10.5281/zenodo.24362980).

The model weights are offered under Apache License 2.0. Consult the model
license and acceptable-use file in the official record. The BirdNET-Pi source
retains its own [licence](../LICENSE) and upstream attribution.
