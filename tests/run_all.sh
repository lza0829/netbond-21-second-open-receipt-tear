#!/usr/bin/env bash
# 一键跑全部争配验收夹具。每个脚本独立起真实 uvicorn + 临时库，互不串账。
set -u
cd "$(dirname "$0")"
PY="$(cd .. && pwd)/.venv/bin/python"
[ -x "$PY" ] || PY="python3"
status=0
for f in t1_fork_pair.py t2_concurrent_crash.py t3_credential_ownership.py t4_reject_triple.py t5_lever_flip.py t6_cred_bound_ownership.py; do
  echo
  echo "############################################################"
  echo "# 跑 $f"
  echo "############################################################"
  "$PY" "$f" || status=1
done
echo
if [ "$status" -eq 0 ]; then
  echo "全部夹具通过"
else
  echo "存在失败项，见上方 FAIL"
fi
exit "$status"
