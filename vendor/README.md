# Bundled Python packages

Wheels were downloaded from PyPI with `pip download --only-binary=:all: --no-deps --python-version 3.12 --platform win_amd64`. Each SHA-256 below is the wheel hash published by PyPI and matches the downloaded wheel.

| Package | Version | PyPI source | Wheel SHA-256 | License |
| --- | --- | --- | --- | --- |
| zstandard | 0.25.0 | https://pypi.org/project/zstandard/0.25.0/ | `ffef5a74088f1e09947aecf91011136665152e0b4b359c42be3373897fb39b01` | BSD-3-Clause |
| markdown-it-py | 4.0.0 | https://pypi.org/project/markdown-it-py/4.0.0/ | `87327c59b172c5011896038353a81343b6754500a08cd7a4973bb48c6d578147` | MIT |
| mdurl | 0.1.2 | https://pypi.org/project/mdurl/0.1.2/ | `84008a41e51615a49fc9966191ff91509e3c40b939176e643fd50a5c2196b8f8` | MIT |
| msgpack | 1.1.2 | https://pypi.org/project/msgpack/1.1.2/ | `1de460f0403172cff81169a30b9a92b260cb809c4cb7e2fc79ae8d0510c78b6b` | Apache-2.0 |

`common/` contains the runtime Python modules for markdown-it-py and mdurl. `cp312-win_amd64/` contains the CPython 3.12 x64 Windows modules for zstandard and msgpack; zstandard's C backend is included. Package license files are retained beside each package's modules.
