# BirdNET-Pi V3

Local acoustic monitoring based on [Nachtzuster/BirdNET-Pi](https://github.com/Nachtzuster/BirdNET-Pi), with BirdNET+ Global 12K 3.0.1, geographic filtering, recording modes and manual detection review.

**Current release:** [v3.0.1](https://github.com/iiukolov-max/BirdNET-Pi_v3/releases/tag/v3.0.1) Р’В· [Release notes](RELEASE_NOTES.md) Р’В· [Published releases](https://github.com/iiukolov-max/BirdNET-Pi_v3/releases)

## Features

- BirdNET+ Global 12K with 11,725 sound classes, including 9,788 bird species, and BirdNET Geomodel 3.0.5 matched by BirdNET ID.
- **Normal** automatic monitoring and **Economy** recording with manual archive analysis.
- Local inference with the FP16 pruned TFLite export or [Windows CPU/NVIDIA CUDA inference](pc_analysis/README.md) with the full FP16 ONNX export.
- Manual TP/FP review, CSV export and [durable archive analysis history](docs/ANALYSIS_HISTORY.md).
- [Fast Settings](docs/SETTINGS.md): apply only changes and control optional services.
- Disk-limit cleanup removes the oldest archive and detection audio together with linked copies and matching PNG spectrograms. Protected recordings are skipped.

## Install

The Raspberry Pi configuration was tested on **Raspberry Pi OS Lite 64-bit Trixie**, including Zero 2 W. Use a new SD card, enable SSH and configure networking. Log in as your regular installation user; sudo may request a password.

Orange Pi support was contributed and hardware-tested by [miketimofeev](https://github.com/miketimofeev) in [PR #1: Add orangepi support](https://github.com/iiukolov-max/BirdNET-Pi_v3/pull/1). Our integration and reboot checks were performed on Raspberry Pi. The installer uses the current account and its home directory rather than requiring the username `pi`.

Install the current release:

```bash
curl -fsSL https://raw.githubusercontent.com/iiukolov-max/BirdNET-Pi_v3/v3.0.1/newinstaller.sh -o birdnet-install.sh && BIRDNET_FORK_REF=v3.0.1 bash birdnet-install.sh
```

For **Raspberry Pi Zero 2 W without a display or camera**, add `--zero2-headless` to the installer command. This Raspberry Pi profile backs up boot settings, applies `cma=0` and `gpu_mem=16`, disables graphics/camera and adds 1 GiB disk swap while retaining zram. Do not select this profile for Orange Pi.

After successful installation, run `sudo reboot` and open `http://<device-hostname>.local` or the device's IP address. Check location, audio format and recording length in **Tools РІвЂ вЂ™ Settings**. Confirm that recording and analysis work. Installation downloads dependencies and checksum-verified model files; recognition then runs locally.

The fresh installer refuses an existing installation. See [updates and recovery](docs/UPDATES_AND_RECOVERY.md) for updates, and [Trixie setup](docs/TRIXIE_INSTALLATION.md) for Raspberry Pi checks.

The optional [optimized TFLite runtime](docs/TFLITE_RUNTIME.md) has separate ARM64 packages for Bookworm/Python 3.11 and Trixie/Python 3.13. Bookworm native-component checks do not establish a complete Bookworm installation test.

## Global 12K on Raspberry Pi and Windows

The default model is Global 12K 3.0.1 with Geomodel 3.0.5. The geographic
filter uses the device coordinates and recording date. Acoustic classes absent
from the geomodel remain eligible. The V2.4 and original 6K models remain available
for local inference. V3 sensitivity is fixed at 1.0.

Existing Preview 3.1 installations switch to Global 12K during the normal Pi
code update. Geomodel 3.0.4 switches to 3.0.5. The updater retains location,
thresholds, recording mode and remote computer settings. For remote analysis,
update the PC package as well. The installer verifies model and label hashes from
the [official model release](https://zenodo.org/records/24362980).

## Documentation and sources

- [Recording modes and service policy](docs/RECORDING_MODES.md)
- [Archive performance](docs/ARCHIVE_PERFORMANCE.md)
- [Boot history, RTC and microphone diagnostics](docs/STARTUP_LOGGING.md)
- [Detailed project notes](docs/PROJECT_DETAILS.md)
- [V2.4 versus V3 field comparison](docs/model-comparison/field-comparison.md)
- [Model sources and terms](docs/MODEL_SOURCES.md)
- [Preserved upstream README](docs/UPSTREAM_README.md) Р’В· [Source licence](LICENSE)

This fork retains upstream attribution and licence terms. Models have separate terms; see their linked sources.
