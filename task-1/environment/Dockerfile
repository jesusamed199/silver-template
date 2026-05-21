FROM us-docker.pkg.dev/afterqueryai/silver-repo-images/repo-1-2eel1:v3@sha256:9a04b138392fef841f3e3bc647e27a31a4c5556ce9ec07fcb7d7555f7fadf070

USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app/repo-1

# Zip can nest repo-1/repo-1/.git; flatten so /app/repo-1 is the git root.
RUN set -eu \
 && if [ ! -d .git ] && [ -d repo-1/.git ]; then \
      cp -a repo-1/. . && rm -rf repo-1 && chown -R 10001:10001 /app/repo-1; \
    fi

# Pin commit on the outer repo (/app/repo-1/.git); skip if .git or object missing.
RUN set -eu \
 && PIN=40ca29b62ed278538f923f39be449530b81bd9fa \
 && if [ -d /app/repo-1/.git ] \
      && git -C /app/repo-1 rev-parse --verify "${PIN}^{commit}" >/dev/null 2>&1; then \
      git -C /app/repo-1 reset --hard "$PIN" \
      && git -C /app/repo-1 clean -fd \
      && git -C /app/repo-1 checkout "$PIN"; \
    fi \
 && chown -R 10001:10001 /app/repo-1

# Trial verifier logs are bind-mounted from the host; world-writable /logs avoids RewardFileNotFoundError when UID/GID do not match the image USER on Linux CI.
RUN mkdir -p /logs/verifier \
 && chmod 1777 /logs /logs/verifier

# /work/data is used by corpus + answer paths; /work/pyawips is best-effort symlinked
# for test.sh's SWE_REPO_ROOT fallback (ok if the source path doesn't exist in this image).
RUN set -eu \
 && mkdir -p /work/data \
 && { [ -d /app/repo-1/pyawips ] && ln -sfn /app/repo-1/pyawips /work/pyawips; } || true

# Install verifier deps into the system site-packages as root so the verifier (runs as root at container
# exec) can `import pytest`. Do NOT reinstall pyawips here: the cloud base image's source layout differs
# from our local mirror, so `pip install -e .` would fail. solve.sh injects pyawips.analysis/ directly
# into the live install directory via pyawips.__path__ at trial time.
RUN pip install --no-cache-dir --break-system-packages pytest jsonschema hypothesis \
 || pip install --no-cache-dir pytest jsonschema hypothesis

# Sanity: verify pyawips + verifier deps are importable by the python that test.sh/run_script.sh uses.
RUN python3 -c "import pytest, jsonschema, hypothesis, pyawips, pyawips.edex.plugin.nonconvsigmet.separator; print(pytest.__version__, pyawips.__file__)"

# Seed verifier rewards at container start (bind-mounted /logs/verifier). Harbor may run the verifier with
# `docker compose exec -it`; without a TTY that can skip test.sh entirely—writes here avoid RewardFileNotFoundError.
# Final ENTRYPOINT overrides any base image entrypoint; CMD matches Harbor compose `sh -c sleep infinity`.
USER root
ENTRYPOINT ["/bin/sh", "-c", "mkdir -p /logs/verifier /logs/agent; chmod 1777 /logs /logs/verifier /logs/agent 2>/dev/null || true; printf '0\\n' > /logs/verifier/reward.txt; printf '{\"overall_score\": 0.0}\\n' > /logs/verifier/reward.json; exec \"$@\"", "--"]
CMD ["sh", "-c", "sleep infinity"]
