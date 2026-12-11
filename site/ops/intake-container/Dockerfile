# The intake validator's image (README.md): scripts/articles/intake_worker.py at the
# pinned VALIDATOR_COMMIT, not at the commit this image is built from, under CPython
# 3.12 with the hash-pinned requirements.txt. Built by Cloudflare's Workers Builds
# from this directory; nobody builds it locally to deploy. A statement set is checked
# against its extraction package by scripts/articles/verify_statements.py, which reads
# the pipeline's own readers, renderer and gate, so scripts/pipeline's top level, gate/,
# contribute/ and run/ are copied beside scripts/articles.
#
# The pin is the file VALIDATOR_COMMIT beside this Dockerfile, a COPY rather than a
# build argument so no build can override it. test/pin.test.ts holds it equal to
# .github/workflows/intake-validator.yml's VALIDATOR_COMMIT, and requirements.txt
# byte-equal to .github/intake-validator/requirements.txt.

# ---- the validator's sources, at the pin ------------------------------------------------
FROM docker.io/alpine/git:v2.56.1@sha256:e4b3f90659bd0bb4f68a3ebbefe976ec5d7b65e9299ec7f11448ecb876b719ec AS source
COPY VALIDATOR_COMMIT /pin
RUN set -eu; \
    pin=$(cat /pin); \
    case "$pin" in *[!0-9a-f]*) echo "VALIDATOR_COMMIT is not a full lowercase commit: $pin" >&2; exit 1;; esac; \
    test "${#pin}" -eq 40 || { echo "VALIDATOR_COMMIT is not a full commit: $pin" >&2; exit 1; }; \
    git init -q /src; \
    git -C /src fetch -q --depth=1 https://github.com/Deicyde/WikiLean.git "$pin"; \
    git -C /src -c advice.detachedHead=false checkout -q --detach FETCH_HEAD; \
    head=$(git -C /src rev-parse HEAD); \
    test "$head" = "$pin" || { echo "checked out $head, VALIDATOR_COMMIT is $pin" >&2; exit 1; }; \
    mkdir -p /out/scripts/articles /out/scripts/pipeline/gate /out/scripts/pipeline/contribute \
      /out/scripts/pipeline/run /out/site /out/wiki/src/vendor /out/selftest; \
    cp /src/scripts/articles/*.py /out/scripts/articles/; \
    cp /src/scripts/pipeline/*.py /out/scripts/pipeline/; \
    cp /src/scripts/pipeline/gate/*.py /out/scripts/pipeline/gate/; \
    cp /src/scripts/pipeline/contribute/*.py /out/scripts/pipeline/contribute/; \
    cp /src/scripts/pipeline/run/*.py /out/scripts/pipeline/run/; \
    cp /src/site/*.py /out/site/; \
    cp -R /src/wiki/src/vendor/literature-links /out/wiki/src/vendor/; \
    cp -R /src/scripts/pipeline/fixtures/recordset /out/selftest/recordset; \
    printf '%s\n' "$head" > /out/VALIDATOR_COMMIT

# ---- the runtime ------------------------------------------------------------------------
FROM docker.io/library/python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
COPY requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-deps --require-hashes --requirement /tmp/requirements.txt \
    && rm /tmp/requirements.txt
COPY --from=source /out/scripts /opt/validator/scripts
COPY --from=source /out/site /opt/validator/site
COPY --from=source /out/wiki /opt/validator/wiki
COPY --from=source /out/VALIDATOR_COMMIT /opt/validator/VALIDATOR_COMMIT
COPY entrypoint.sh /usr/local/bin/intake-pass
WORKDIR /opt/validator
# Bytecode, compiled here by this interpreter, for the pinned sources and for the
# standard library (the base image ships none), so a pass does not recompile argparse,
# urllib, build_store.py and the rest every minute (-B only stops writing .pyc files; it
# still reads them). Measured at 1/4 vCPU, it cuts an idle pass from 0.74 to 0.19 CPU-s.
# checked-hash, so a rewritten file time cannot silently disable them; a source that
# differs from its .pyc still runs as the source.
RUN python -m compileall -q -j 0 --invalidation-mode checked-hash \
      "$(python -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')" \
      /opt/validator/scripts/articles /opt/validator/scripts/pipeline /opt/validator/site
# The checker refuses any other interpreter (build_store.interpreter_problem); so does
# this build. Then the pinned checker must accept the repository's own sealed fixture.
RUN python -B -E -s -c "import sys; sys.path.insert(0, 'scripts/articles'); import build_store; problem = build_store.interpreter_problem(); print(problem or 'interpreter: ' + sys.version.split()[0]); sys.exit(1 if problem else 0)"
# A statement set is checked by modules imported lazily, inside the functions that need
# them, and a failed import there is a failed verdict, not a failed build: so every module
# the validator can reach is imported here, and a pin missing one of their files fails.
RUN python -B -E -s scripts/articles/verify_statements.py --check-imports
RUN --mount=type=bind,from=source,source=/out/selftest,target=/selftest \
    python -B -E -s scripts/articles/verify_submission.py --record-set /selftest/recordset \
      --machine-id image-selftest --out /dev/null
RUN useradd --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --uid 10001 validator
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/intake-pass"]
