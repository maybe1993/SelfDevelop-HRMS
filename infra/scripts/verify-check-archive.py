"""核对已归档的测试报告与历次清单。只读取文件，不执行归档的脚本。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def unique_keys(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError('清单含有重复项目')
        values[key] = value
    return values


def check_archive(directory, expected_digest=None):
    root = directory.resolve(strict=True)
    manifests = {1: root / 'archive-manifest.json'}
    for path in root.glob('archive-manifest-r*.json'):
        match = re.fullmatch(r'archive-manifest-r([1-9][0-9]*)\.json', path.name)
        if not match or int(match[1]) in manifests:
            raise ValueError('存在无法辨认的清单版本')
        manifests[int(match[1])] = path
    if sorted(manifests) != list(range(1, len(manifests) + 1)):
        raise ValueError('归档清单版本不连续，请核对原件')
    previous = None
    previous_hash = None
    originals = {}
    for number, path in sorted(manifests.items()):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'第 {number} 版清单不是独立文件')
        content = path.read_bytes()
        data = json.loads(content, object_pairs_hook=unique_keys)
        if not isinstance(data, dict) or data.get('scope') != 'PUBLIC_REPORT_AND_RUNNER_ARCHIVE_ONLY':
            raise ValueError(f'第 {number} 版清单格式不符')
        files = data.get('source_files_copied_without_changes')
        if not isinstance(files, dict) or not files:
            raise ValueError(f'第 {number} 版缺少原件清单')
        if previous is not None:
            if data.get('previous_manifest') != previous.name or data.get('previous_manifest_sha256') != previous_hash:
                raise ValueError(f'第 {number} 版与上一版清单不一致')
            if any(files.get(name) != original for name, original in originals.items()):
                raise ValueError(f'第 {number} 版删除或更改了已登记的原件')
            additions = data.get('added_source_files')
            if not isinstance(additions, list) or sorted(additions) != sorted(files.keys() - originals.keys()):
                raise ValueError(f'第 {number} 版新增项目与清单不符')
        originals = files
        previous, previous_hash = path, hashlib.sha256(content).hexdigest()
    if expected_digest is not None and previous_hash != expected_digest:
        raise ValueError('最新清单与指定版本不符')
    for name, fingerprint in originals.items():
        path = root / name
        if not isinstance(fingerprint, str) or not re.fullmatch('[a-f0-9]{64}', fingerprint):
            raise ValueError('原件核对码不完整')
        if Path(name).is_absolute() or path.resolve() != path or not path.is_relative_to(root):
            raise ValueError('原件位置不是清单目录内的独立文件')
        if not path.is_file() or digest(path) != fingerprint:
            raise ValueError(f'原件缺少或内容不符：{name}')
    return dict(status='PASS', manifests=len(manifests), originals=len(originals),
                latest_manifest=previous.name, latest_manifest_sha256=previous_hash)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path, help='存放清单和公开原件的目录')
    parser.add_argument('--expected-sha256', help='按指定版本的最新清单核对')
    args = parser.parse_args()
    try:
        result = check_archive(args.archive, args.expected_sha256)
    except (OSError, ValueError, TypeError) as error:
        print(f'归档核对未通过。{error}', file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False))
