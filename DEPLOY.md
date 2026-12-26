# Deployment Guide

## Docker Compose

The simplest way to run RoboDoze locally or on a single host.

### 1. Create your env file

```bash
cp .env.example .env
```

Edit `.env` and set your Discord bot token:

```
DISCORD_TOKEN=your_actual_token_here
```

> **Never commit `.env`.** It is already in `.gitignore`.

### 2. Build and start

```bash
docker compose up --build -d
```

### 3. Verify

```bash
docker compose logs -f
curl http://localhost:8080/healthz   # always 200 while the container is alive
curl http://localhost:8080/readyz    # 200 after Discord on_ready fires
curl http://localhost:8080/metrics   # Prometheus exposition format
```

### Update flow

```bash
docker compose up --build -d
```

Compose will rebuild the image and recreate the container automatically.

### Tear down

```bash
docker compose down
```

---

## Pulling from GHCR

Pre-built images are published to GitHub Container Registry on every push to `main`, and rebuilt weekly for base-image fixes. No semantic versioning — tags are:

| Tag | Meaning |
|---|---|
| `latest` | most recent build from `main` |
| `main` | same as `latest`, branch-named |
| `sha-<short-sha>`, `<short-sha>` | exact commit (e.g. `sha-a1b2c3d`, `a1b2c3d`) |
| `sha-<short-sha>-r<YYYYMMDD>` | weekly rebuild of that commit |

```bash
docker pull ghcr.io/mikegio27/robodoze:latest
```

Pin a short-sha tag for anything long-lived; `latest` and `main` move on every push (`latest` on the weekly rebuild too).

CI (`.github/workflows/docker.yml`) runs `ruff check`, `ruff format --check` and the unit
tests first. The image is only built and pushed if they pass.

---

## Production (homelab, GitOps)

The production manifests are not in this repo. They are the `discord` app of the separate homelab
repo (namespace `discord`), and Argo CD applies them:

| File | Contents |
|---|---|
| `deployment.yaml` | the pinned `image:`, `replicas: 1`, `strategy: Recreate`, probes, `prometheus.io/*` annotations |
| `configmap.yaml` | `COMMAND_PREFIX` (`rd-`), `LOG_LEVEL`, `LOG_FORMAT` (`json`), `HEALTH_PORT`, `DOZAI_URL`, `DOZAI_MODEL`, `DOZAI_WEB`, `LOBBY_URL`, `GAMES_GUILD_IDS` |
| `dozai-sealed-secret.yaml` | `DOZAI_TOKEN`: the dozai service client `robodoze` (interactive), sealed |
| `lobby-sealed-secret.yaml` | `LOBBY_BOT_TOKEN`: lobby's bot API token (dozy-lobby), sealed. Unset = the game-server commands are off |
| `harbor-pull.sealed.yaml` | pull credentials for the homelab's own registry |
| `networkpolicy.yaml` | what may reach the pod and what the pod may reach; a new in-cluster dependency needs a rule here |
| `namespace.yaml`, `kustomization.yaml` | namespace and kustomize wiring |

`DISCORD_TOKEN` comes from the Secret `robodoze-secret`, which is created out of band and
never committed.

### Shipping a new build

1. Push to `main` here and wait for the Actions run to go green.
2. The homelab's registry copies the new `sha-<short-sha>` tag within a few minutes, and Kargo
   offers it as Freight.
3. Click Promote on Stage `prod` of the Kargo project `kargo-robodoze`. Kargo commits the tag to the
   homelab repo and Argo CD applies it. The `Recreate` strategy stops the old pod before starting
   the new one, so there is a short outage but never two bots answering at once. Don't edit the
   tag by hand.

The `homelab-ship` Claude Code skill checks the build, names the Freight to promote, and verifies
the rollout after the click.

### Verify

```bash
kubectl -n discord rollout status deploy/robodoze
kubectl -n discord logs -f deploy/robodoze     # JSON lines (LOG_FORMAT=json)
kubectl -n discord port-forward deploy/robodoze 8080:8080 &
curl http://localhost:8080/readyz
```

---

## Observability (LGTM stack)

The bot exposes Prometheus metrics on the same port as the health server at
`GET /metrics` (default `:8080`). In the homelab, Alloy scrapes it via these pod
annotations (already set in `deployment.yaml`). The Grafana dashboard is
`robodoze-dashboard.json` in the homelab repo's `grafana` app.

```yaml
metadata:
  annotations:
    prometheus.io/scrape: "true"
    prometheus.io/port: "8080"
    prometheus.io/path: "/metrics"
```

### Metrics emitted

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `robodoze_guilds` | gauge | — | Servers the bot is in |
| `robodoze_voice_connections_active` | gauge | — | Live voice connections |
| `robodoze_players_active` | gauge | — | Active music players |
| `robodoze_queued_tracks` | gauge | — | Tracks queued across all players |
| `robodoze_commands_total` | counter | `command`, `status` | Commands invoked (success/error) |
| `robodoze_command_duration_seconds` | histogram | `command` | Command handling latency |
| `robodoze_tracks_queued_total` | counter | `kind` (play/playlist) | Tracks added to a queue |
| `robodoze_streams_started_total` | counter | — | Audio streams started |
| `robodoze_audio_bytes_streamed_total` | counter | — | PCM bytes streamed to Discord |
| `robodoze_stream_errors_total` | counter | `stage` (resolve/playback) | Stream failures |
| `robodoze_source_resolve_seconds` | histogram | — | yt-dlp resolution time |
| `robodoze_voice_lost_total` | counter | `result` (rejoined/gave_up) | Voice lost mid-queue; whether someone rejoined within 5 min |
| `robodoze_asks_total` | counter | `status` (ok/error) | `ask` questions answered |
| `robodoze_ask_duration_seconds` | histogram | — | Question to answer (queue, web search, generation) |
| `robodoze_games_commands_total` | counter | `command` (games/game/start/stop/restart), `result` | Game-server commands. `result`: ok, forced, cancelled, players_online, pending, usage, denied (wrong guild), not_found, ambiguous, already_running, host_full, failed, stopped, timeout, error. A watched start counts once, when it finishes |

Standard `python_*` / `process_*` runtime metrics are included automatically.
