"""只读指定的静态证据，离线生成两个并发档位共用的受测文件包。"""
import argparse
import hashlib
import json
import os
from pathlib import Path

from target_config import LOCK_NAME, RUNTIME_FILES, lock_from_evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-manifest", type=Path, required=True)
    parser.add_argument("--candidate-receipt", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="尚不存在的本地输出目录")
    args = parser.parse_args()
    try:
        target = lock_from_evidence(args.source_manifest, args.candidate_receipt)
        template = Path(__file__).resolve().parent
        contents = {name: (template / name).read_bytes() for name in RUNTIME_FILES}
        contents[LOCK_NAME] = (json.dumps(target, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
        os.umask(0o077)
        args.output.mkdir(mode=0o700)
        checksums = []
        for name, raw in contents.items():
            with (args.output / name).open("xb") as dest:
                dest.write(raw)
            checksums.append(f"{hashlib.sha256(raw).hexdigest()}  {name}\n")
        with (args.output / "SHA256SUMS").open("x", encoding="utf-8") as dest:
            dest.writelines(checksums)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"{target['revision']}  {target['source_files']} files  {target['source_manifest_sha256']}")


if __name__ == "__main__":
    main()
