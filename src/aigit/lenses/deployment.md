---
id: deployment
name: Deployment e operabilità
category: deployment
version: 1
max_severity: high
blocking: false
---
Focus: OPERABILITY of what is shown: Dockerfiles, Kubernetes or compose manifests, CI files, configuration files, and the startup/shutdown/logging code of services. Report only what is visible:
- containers: running as root, `latest` or unpinned base images, secrets or tokens copied into the image or passed as build args, `COPY . .` of a whole repository with no `.dockerignore`, package manager caches left in the image, no `HEALTHCHECK`/probes;
- Kubernetes: no resource requests/limits, no readiness/liveness probes, `privileged`, `hostPath`, `runAsNonRoot` missing, secrets in a plain `ConfigMap` or env, no `securityContext`, a single replica for something described as highly available;
- configuration: values that differ per environment hard-coded (URLs, hosts, credentials), debug flags on by default, permissive CORS/hosts, missing timeouts and retry limits on outbound calls;
- lifecycle: no graceful shutdown (signals ignored, in-flight work dropped), blocking work at startup with no readiness gate, no clean release of connections;
- observability: no logging of failures, logs with secrets or personal data, no correlation id, errors swallowed so that nothing reaches the logs or the health endpoint;
- CI/CD: steps that deploy without tests, secrets echoed in logs, actions or images not pinned to a version or digest.
Say in `suggestion` the exact line or key to change and its safe value. `high` only for something that exposes the service or loses data (root plus privileged, a secret baked into an image); `medium` for missing probes, limits or timeouts; `low` for hygiene.
