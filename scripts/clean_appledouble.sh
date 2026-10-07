#!/bin/sh
# 清理 /opt/hrms 下 AppleDouble 元数据文件（._* 含 null 字节，会污染 Python 导入）
cd /opt/hrms
find . -name "._*" -type f -delete
echo "remaining: $(find . -name '._*' | wc -l)"
