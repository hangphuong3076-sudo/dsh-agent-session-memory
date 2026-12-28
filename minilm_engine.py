"""Host selection and lazy loading of the pinned Windows x64 inference runtime."""
import importlib.util
import sys
from functools import lru_cache
from pathlib import Path
from threading import Lock

from fetch_minilm import checksum

BUNDLED = sys.platform == 'win32' and 'AMD64' in sys.version and sys.implementation.name == 'cpython'
ROOT = Path(__file__).resolve().parent / 'vendor/minilm-win-x64'
NATIVE = {'onnxruntime': ROOT/'onnxruntime/onnxruntime.dll', 'tokenizers': ROOT/'tokenizers/tokenizers.pyd'}
TOKEN_SHA = 'c177badc74d3dcbaf2d10f57b8f2f7e7e2ab8661bb1ea80666f170675664575c'
_LOCK = Lock()


def available(name):
    if BUNDLED and name in NATIVE:
        return NATIVE[name].is_file()
    return importlib.util.find_spec(name) is not None


@lru_cache(maxsize=1)
def _bundled_tokenizer():
    # PyO3 can be initialized only once. Serialize the first load and use a private module key.
    name = '_asm_minilm.tokenizers'
    path = NATIVE['tokenizers']
    with _LOCK:
        module = sys.modules.get(name)
        if module is None:
            if checksum(path) != TOKEN_SHA:
                raise ImportError('内置分词器校验未通过')
            spec = importlib.util.spec_from_file_location(name, path)
            if spec is None or spec.loader is None:
                raise ImportError('无法读取内置分词器')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            sys.modules[name] = module
        if Path(module.__file__).resolve() != path.resolve():
            raise ImportError('分词器路径冲突，请重启宿主')
        return module.Tokenizer


def tokenizer_type():
    if BUNDLED:
        return _bundled_tokenizer()
    from tokenizers import Tokenizer
    return Tokenizer


def probe(name):
    if BUNDLED and name == 'onnxruntime':
        from ort_minilm import runtime
        runtime(NATIVE[name])
    elif name == 'tokenizers':
        tokenizer_type()
    else:
        importlib.import_module(name)


def session(path):
    if BUNDLED:
        from ort_minilm import MiniLMSession
        return MiniLMSession(NATIVE['onnxruntime'], path)
    import os
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = min(4, os.cpu_count() or 1)
    options.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), options, providers=['CPUExecutionProvider'])


if __name__ == '__main__':
    # Use the same encoder, integrity checks and native libraries as a user query.
    import os
    os.environ['AGENT_MEMORY_MODEL_DIR'] = sys.argv[1]
    import minilm
    result = minilm.embed(['本地推理验证'])
    if result.shape != (1, minilm.WIDTH) or not 0.999 < float(result[0] @ result[0]) < 1.001:
        raise RuntimeError('语义向量自检失败')
