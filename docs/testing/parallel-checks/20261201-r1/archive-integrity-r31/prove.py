from pathlib import Path
import hashlib, json, shutil, subprocess, sys, tarfile, tempfile

stage = Path(__file__).resolve().parent
expected = json.loads((stage / 'expected.json').read_bytes())
program = stage / 'verify-check-archive.py'
bundle = stage / 'archive.tar.gz'
for path, key in [(program, 'program'), (bundle, 'archive')]:
    assert hashlib.sha256(path.read_bytes()).hexdigest() == expected[key]
with tempfile.TemporaryDirectory(dir=stage) as tmp:
    with tarfile.open(bundle) as tar:
        assert all(m.isfile() and Path(m.name).parts[0] == 'archive' and '..' not in Path(m.name).parts for m in tar.getmembers())
        tar.extractall(tmp)
    root = Path(tmp) / 'archive'
    result = subprocess.run([sys.executable, str(program), str(root), '--expected-sha256', expected['head']], capture_output=True)
    assert result.returncode == 0, result.stderr.decode()
    base = json.loads(result.stdout)
    assert base['manifests'] == 31 and base['originals'] == 205
    refused = []
    for case in ('changed_report','missing_manifest','wrong_predecessor','changed_prior_entry','bad_additions','missing_tip'):
        copy = Path(tmp) / case
        shutil.copytree(root, copy)
        tip = copy / 'archive-manifest-r31.json'
        data = json.loads(tip.read_bytes())
        pin = expected['head']
        if case == 'missing_tip':
            tip.unlink()
        elif case == 'missing_manifest':
            (copy / 'archive-manifest-r24.json').unlink()
        elif case == 'changed_report':
            f = copy / data['added_source_files'][0]
            f.write_bytes(f.read_bytes() + b' ')
        else:
            if case == 'wrong_predecessor':
                data['previous_manifest_sha256'] = '0' * 64
            elif case == 'bad_additions':
                data['added_source_files'] = []
            else:
                old = json.loads((copy / 'archive-manifest.json').read_bytes())
                name = next(iter(old['source_files_copied_without_changes']))
                data['source_files_copied_without_changes'][name] = '1' * 64
            tip.write_text(json.dumps(data))
            pin = hashlib.sha256(tip.read_bytes()).hexdigest()
        bad = subprocess.run([sys.executable, str(program), str(copy), '--expected-sha256', pin], capture_output=True)
        assert bad.returncode == 1 and not bad.stdout
        refused.append(case)
out = dict(archive_check=base, rejected_changes=refused, isolated_copy_cleaned=True, status='PASS')
(stage / 'verification.json').write_text(json.dumps(out, indent=2) + '\n')
print(json.dumps(out))
