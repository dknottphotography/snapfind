#!/usr/bin/env bash
# Build dist/moments-lambda.zip — a Lambda deployment package for both
# functions in template.yaml (ApiFunction: lambda_handler.handler,
# DerivativeFunction: lambda_handler.derivative_handler).
#
# The normal deploy path is `sam build && sam deploy` (see README);
# this script is the fallback for uploading a zip by hand in the AWS
# console, and a quick way to check package size locally.
#
# Dependencies are installed for the Lambda target (python3.12, arm64)
# using binary wheels only, so this works from an x86_64 laptop or
# CloudShell. boto3/botocore/s3transfer are EXCLUDED: the Lambda
# python3.12 runtime provides boto3, and bundling it would add
# ~15 MB for no benefit. (SAM builds include the pinned boto3 from
# requirements.txt — also fine, just bigger.)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$REPO_ROOT/backend"
DIST="$REPO_ROOT/dist"
BUILD_DIR="$DIST/lambda-build"
ZIP_PATH="$DIST/moments-lambda.zip"
PYTHON="${PYTHON:-python3}"

rm -rf "$BUILD_DIR" "$ZIP_PATH"
mkdir -p "$BUILD_DIR"

# Filter boto3 (runtime-provided) out of the requirements.
FILTERED_REQ="$(mktemp)"
trap 'rm -f "$FILTERED_REQ"' EXIT
grep -v -i -E '^[[:space:]]*(boto3|botocore|s3transfer)([=<>!~;[[:space:]]|$)' \
  "$BACKEND/requirements.txt" > "$FILTERED_REQ" || true

echo "Installing dependencies for python3.12 / arm64 (binary wheels only)…"
if ! "$PYTHON" -m pip install \
      --quiet \
      --disable-pip-version-check \
      --target "$BUILD_DIR" \
      --requirement "$FILTERED_REQ" \
      --platform manylinux2014_aarch64 \
      --only-binary=:all: \
      --implementation cp \
      --python-version 3.12 \
      --abi cp312; then
  echo "ERROR: arm64 wheel install failed." >&2
  echo "A dependency may not publish a manylinux2014_aarch64 cp312 wheel." >&2
  echo "Use 'sam build' instead (it resolves the same target), or pin a" >&2
  echo "version that ships an arm64 wheel. Not falling back to a local-arch" >&2
  echo "install: that zip would crash on Lambda with import errors." >&2
  exit 1
fi

# Belt and braces: drop boto3 if something pulled it in transitively.
rm -rf "$BUILD_DIR/boto3" "$BUILD_DIR/botocore" "$BUILD_DIR/s3transfer" \
       "$BUILD_DIR"/boto3-*.dist-info "$BUILD_DIR"/botocore-*.dist-info \
       "$BUILD_DIR"/s3transfer-*.dist-info

echo "Copying backend code…"
# Top-level backend modules only; tests and caches stay out.
for f in "$BACKEND"/*.py; do
  case "$(basename "$f")" in
    test_*.py|*_test.py) echo "  skip test: $(basename "$f")" ;;
    *) cp "$f" "$BUILD_DIR/" ;;
  esac
done
if [ -d "$BACKEND/assets" ]; then
  cp -r "$BACKEND/assets" "$BUILD_DIR/assets"
fi
# Explicitly excluded: backend/static/ (runtime files), __pycache__.
find "$BUILD_DIR" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$BUILD_DIR" -name '*.pyc' -delete

if [ ! -f "$BUILD_DIR/lambda_handler.py" ]; then
  echo "ERROR: backend/lambda_handler.py not found — zip would have no handler." >&2
  exit 1
fi

echo "Zipping…"
"$PYTHON" - "$BUILD_DIR" "$ZIP_PATH" <<'PYEOF'
import os, sys, zipfile
build, zip_path = sys.argv[1], sys.argv[2]
count = 0
with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for root, dirs, files in os.walk(build):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(root, name)
            z.write(full, os.path.relpath(full, build))
            count += 1
print(f"  {count} files")
PYEOF

SIZE_BYTES="$(stat -c %s "$ZIP_PATH" 2>/dev/null || stat -f %z "$ZIP_PATH")"
SIZE_MB="$(awk -v b="$SIZE_BYTES" 'BEGIN { printf "%.1f", b / 1048576 }')"
echo "Built $ZIP_PATH"
echo "Size: ${SIZE_MB} MB (${SIZE_BYTES} bytes)"
echo "Handlers: lambda_handler.handler / lambda_handler.derivative_handler (python3.12, arm64)"
