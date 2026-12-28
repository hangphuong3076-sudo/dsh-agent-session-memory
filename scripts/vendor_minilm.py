"""Stage the two unmodified Windows CPU binaries from verified upstream wheels, offline."""
from hashlib import sha256
from pathlib import Path
import sys
from zipfile import ZipFile

VENDOR = Path(__file__).resolve().parents[1] / 'vendor/minilm-win-x64'
ORT = '1f9cc0a55349c584f083c1c076e611a7c35d5b867d5d6e6d6c823bf821978088'
TOK = '65fd6e3fb11ca1e78a6a93602490f134d1fdeb13bcef99389d5102ea318ed138'
FILES = {
    'onnxruntime/onnxruntime.dll': 'c23ac24e40ef4f94201d2b9265482ec211a28dfbf2c480273de35db97a38adbb',
    'onnxruntime/LICENSE': 'c250d6278f0b47a6439fb7592b08b58a55eb9f535aa49a1db63211c3f982b674',
    'onnxruntime/ThirdPartyNotices.txt': 'e00f828e0a33de591a355ae6606d2625f5758da7d2c844db7821c9dd3e3647b6',
    'onnxruntime/Privacy.md': 'bfb7712b075f3f07e3ebee5dc2a296d1de32dbf71ad28663f73d1538cb6c3b08',
    'tokenizers/tokenizers.pyd': 'c177badc74d3dcbaf2d10f57b8f2f7e7e2ab8661bb1ea80666f170675664575c',
    'tokenizers/LICENSE': 'c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4',
}

def check(data, digest, label):
    if sha256(data).hexdigest()!=digest:
        raise ValueError('SHA-256 mismatch for '+label)

def verify():
    if {p.relative_to(VENDOR).as_posix() for p in VENDOR.rglob('*') if p.is_file()} != set(FILES):
        raise ValueError('Unexpected or incomplete set of Windows inference files')
    for key, digest in FILES.items():
        check((VENDOR/key).read_bytes(), digest, key)

def stage(ort, tok, license_path):
    check(ort.read_bytes(), ORT, 'onnxruntime wheel')
    check(tok.read_bytes(), TOK, 'tokenizers wheel')
    with ZipFile(ort) as o, ZipFile(tok) as t:
        data = {key:o.read(key.replace('onnxruntime/onnxruntime.dll','onnxruntime/capi/onnxruntime.dll'))
                for key in FILES if key.startswith('onnxruntime/')}
        data['tokenizers/tokenizers.pyd'] = t.read('tokenizers/tokenizers.pyd')
        data['tokenizers/LICENSE'] = license_path.read_bytes()
    for key, value in data.items():
        check(value, FILES[key], key)
    for key, value in data.items():
        output = VENDOR/key
        output.parent.mkdir(exist_ok=True, parents=True)
        if output.exists():
            check(output.read_bytes(), FILES[key], key)
        else:
            output.write_bytes(value)
    verify()

if __name__ == '__main__':
    if len(sys.argv)==4:
        stage(*map(Path,sys.argv[1:]))
    elif len(sys.argv)==1:
        verify()
    else:
        raise SystemExit('usage: vendor_minilm.py [ORT_WHEEL TOKENIZERS_WHEEL TOKENIZERS_LICENSE]')
