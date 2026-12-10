import argparse
import json
import os
from pathlib import Path
from dataflow.common import sha256


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,required=True);parser.add_argument('--repo',type=Path,required=True)
    args=parser.parse_args();path=args.root/'runtime/native/source-manifest.json'
    if not path.exists():raise RuntimeError('Native builds missing. Run bash speed/setup-multi.sh inside your allocation.')
    manifest=json.loads(path.read_text());changed=[name for name,value in manifest.items() if not (args.repo/name).is_file() or sha256(args.repo/name)!=value]
    if changed:raise RuntimeError('Native source changed; rerun setup-multi.sh: '+', '.join(changed))
    build=args.root/'runtime/native/checkout-build.json'
    if not build.exists():raise RuntimeError('Checkout build metadata missing; rebuild with dataflow.prepare_native.')
    info=json.loads(build.read_text())
    if info['variant']!=os.environ.get('DF_CHECKOUT_VARIANT','repaired'):
        raise RuntimeError('Checkout variant changed; rebuild with dataflow.prepare_native.')
    if info['variant']=='repaired':
        hashes={p.name:sha256(p) for p in (args.root/'checkout_repairs').glob('*') if p.is_file() and p.suffix in {'.py','.go'}}
        if hashes!=info.get('repair_hashes'):raise RuntimeError('Checkout repairs changed; rebuild with dataflow.prepare_native.')


if __name__=='__main__':main()
