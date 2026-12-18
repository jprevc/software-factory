# The common executor image (ADR 0010, orchestration plan Stage 1). Built by host/factory-isolation-trial.
# Every version is a pin in pins.env, passed as a build arg; nothing here floats.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ARG NODE_MAJOR_VERSION CLAUDE_CODE_VERSION CODEX_VERSION GH_VERSION FACTORY_COMMIT
ENV DEBIAN_FRONTEND=noninteractive \
    DISABLE_TELEMETRY=1 DISABLE_ERROR_REPORTING=1 DISABLE_AUTOUPDATER=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DO_NOT_TRACK=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl git nodejs npm python3 xz-utils \
 && rm -rf /var/lib/apt/lists/*
RUN npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" "@openai/codex@${CODEX_VERSION}" \
 && npm cache clean --force
RUN arch=$(dpkg --print-architecture) \
 && curl -fsSL "https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_linux_${arch}.tar.gz" | tar -xz -C /usr/local --strip-components=1 \
 && gh --version
# Shared skills and rules, built in at the factory repo commit (never mounted from a host home).
COPY skills /opt/factory/skills
COPY config /opt/factory/config
RUN echo "${FACTORY_COMMIT}" > /opt/factory/COMMIT \
 && useradd --create-home --uid 10001 agent
USER agent
WORKDIR /workspace
