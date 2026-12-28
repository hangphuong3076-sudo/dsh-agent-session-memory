# Bundled Python packages

Wheels were downloaded from PyPI with `pip download --only-binary=:all: --no-deps --python-version 3.12 --platform win_amd64`. Each SHA-256 below is the wheel hash published by PyPI and matches the downloaded wheel.

| Package | Version | PyPI source | Wheel SHA-256 | License |
| --- | --- | --- | --- | --- |
| zstandard | 0.25.0 | https://pypi.org/project/zstandard/0.25.0/ | `ffef5a74088f1e09947aecf91011136665152e0b4b359c42be3373897fb39b01` | BSD-3-Clause |
| markdown-it-py | 4.0.0 | https://pypi.org/project/markdown-it-py/4.0.0/ | `87327c59b172c5011896038353a81343b6754500a08cd7a4973bb48c6d578147` | MIT |
| mdurl | 0.1.2 | https://pypi.org/project/mdurl/0.1.2/ | `84008a41e51615a49fc9966191ff91509e3c40b939176e643fd50a5c2196b8f8` | MIT |
| msgpack | 1.1.2 | https://pypi.org/project/msgpack/1.1.2/ | `1de460f0403172cff81169a30b9a92b260cb809c4cb7e2fc79ae8d0510c78b6b` | Apache-2.0 |

`common/` contains the runtime Python modules for markdown-it-py and mdurl. `cp312-win_amd64/` contains the CPython 3.12 x64 Windows modules for zstandard and msgpack; zstandard's C backend is included. Package license files are retained beside each package's modules.

## Windows x64 MiniLM CPU runtime (0.17.0)

These unmodified files come from the pinned public wheels. They do not include model weights or an interpreter.

* Microsoft ONNX Runtime 1.23.2, MIT, [PyPI](https://pypi.org/project/onnxruntime/1.23.2/). The CPU C API library is extracted from onnxruntime-1.23.2-cp313-cp313-win_amd64.whl, SHA-256 1f9cc0a55349c584f083c1c076e611a7c35d5b867d5d6e6d6c823bf821978088. The CPython 3.13 binding is not shipped. See onnxruntime/LICENSE, Privacy.md and ThirdPartyNotices.txt under minilm-win-x64.
* Hugging Face Tokenizers 0.22.1, Apache-2.0, [PyPI](https://pypi.org/project/tokenizers/0.22.1/). The abi3 extension comes from tokenizers-0.22.1-cp39-abi3-win_amd64.whl, SHA-256 65fd6e3fb11ca1e78a6a93602490f134d1fdeb13bcef99389d5102ea318ed138. [Original license](https://github.com/huggingface/tokenizers/blob/v0.22.1/LICENSE) in minilm-win-x64/tokenizers/LICENSE.
* The source tree includes scripts/vendor_minilm.py. Run it with both wheels and the upstream Tokenizers license to stage the pinned files, or without arguments to check the files before packaging.
