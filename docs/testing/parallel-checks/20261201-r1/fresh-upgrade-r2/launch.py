from pathlib import Path
import subprocess
p=Path('/opt/hrms-release-backups/parallel-upgrade-preparation-b864d01-20261201-r2')
assert not Path('/opt/hrms-release-backups/parallel-fresh-demo-upgrade-b864d01-20261201-r2').exists()
r=subprocess.run(['python3', '/opt/hrms-release-backups/parallel-upgrade-preparation-b864d01-20261201-r2/upgrade-fresh-demo-copy.py', '--output', '/opt/hrms-release-backups/parallel-fresh-demo-upgrade-b864d01-20261201-r2', '--source-postgres', 'mk-select-demo-pg', '--restore-helper', '/opt/hrms-release-backups/parallel-upgrade-preparation-20261201-r1/restore-with-annual-history.py', '--source-manifest', '/opt/hrms-release-backups/parallel-opening-b864d01-20261201-r19/source-manifest.json'])
(p/"runner.exit").write_text(str(r.returncode)+"\n")
raise SystemExit(r.returncode)
