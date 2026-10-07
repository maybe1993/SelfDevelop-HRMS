#!/bin/sh
# find null-byte .py files under /app
python3 - <<'EOF'
import os
for root, dirs, files in os.walk('/app'):
    for f in files:
        if f.endswith('.py'):
            p = os.path.join(root, f)
            with open(p, 'rb') as fh:
                if b'\x00' in fh.read():
                    print(p)
EOF
