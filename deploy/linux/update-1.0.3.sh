#!/bin/sh
set -eu
if [ "$(id -u)" -ne 0 ]; then
    echo '请执行 sudo bash ./update.sh' >&2
    exit 1
fi
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR"
sha256sum -c SHA256SUMS
card-audit-admin update --bundle "$SCRIPT_DIR/card-audit-1.0.3-ubuntu22.04-arm64.tar.gz"
card-audit-admin status
echo '升级完成。请刷新浏览器并验证模型；不再执行旧的思考模式补丁脚本。'
