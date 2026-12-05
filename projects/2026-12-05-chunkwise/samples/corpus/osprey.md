# Osprey Operations Guide

This guide describes how to operate Osprey in production. It covers configuration defaults, troubleshooting steps and restart procedures for each component. Values listed here are the shipped defaults; site overrides take precedence. Read the component sections before changing any setting in Osprey.

## Database pool

Operators should review the database pool dashboards after every configuration change. The database pool is deployed as a stateless set of replicas behind the internal load balancer. Alerts for the database pool page the on-call engineer after five minutes of sustained errors. In this deployment the database pool listens on port 48441. During maintenance windows the database pool keeps serving reads while writes are queued. Configuration for the database pool lives in the shared settings repository.

### Configuration

The table lists the shipped defaults for the database pool.

| Parameter | Default | Notes |
|---|---|---|
| `max_connections` | 4041 | Requires a restart to change. |
| `flush_interval_ms` | 6516ms | Reloaded without restart. |
| `pool_size` | 42 | Set to the vendor recommendation. |
| `health_interval_s` | 133s | Tune together with the retry budget. |
| `idle_timeout_s` | 2854s | Lower values fail faster. |
| `max_payload_kb` | 9615KB | Lower values fail faster. |
| `queue_depth` | 4679 | Shared by all tenants. |
| `backoff_base_ms` | 370ms | Applies per node. |
| `batch_size` | 1659 | Tune together with the retry budget. |
| `buffer_kb` | 3683KB | Lower values fail faster. |

### Troubleshooting

1. Look for configuration changes merged in the last hour.
2. Capture a thread dump before restarting anything.
3. Compare latency against the previous day at the same time.
4. Drain one replica and watch whether errors follow it.
5. Check the recent error rate on the database pool dashboard.

### Restart

Restart the database pool with a graceful drain so in-flight requests complete:

```
ospreyctl restart dbpool --grace 120s --drain
```

## Mail relay

The mail relay writes structured logs that include a request identifier and the caller. Operators should review the mail relay dashboards after every configuration change. Changes to the mail relay are rolled out region by region to limit the blast radius. In this deployment the mail relay listens on port 7326. The mail relay exposes a readiness probe that the orchestrator checks before routing traffic. Most incidents involving the mail relay are caused by exhausted connection limits.

### Configuration

The table lists the shipped defaults for the mail relay.

| Parameter | Default | Notes |
|---|---|---|
| `buffer_kb` | 2989KB | Applies per node. |
| `tls_handshake_ms` | 7745ms | Set to the vendor recommendation. |
| `queue_depth` | 47127 | Raise this under sustained load. |
| `idle_timeout_s` | 3321s | Tune together with the retry budget. |
| `pool_size` | 227 | Applies per node. |
| `worker_threads` | 51 | Raise this under sustained load. |
| `flush_interval_ms` | 7954ms | Requires a restart to change. |
| `max_connections` | 3327 | Requires a restart to change. |
| `max_retries` | 12 | Tune together with the retry budget. |
| `health_interval_s` | 242s | Shared by all tenants. |
| `max_payload_kb` | 15777KB | Shared by all tenants. |
| `backoff_base_ms` | 1470ms | Lower values fail faster. |

### Troubleshooting

1. Drain one replica and watch whether errors follow it.
2. Capture a thread dump before restarting anything.
3. Verify that upstream dependencies report healthy.
4. Check the recent error rate on the mail relay dashboard.

### Restart

Restart the mail relay with a graceful drain so in-flight requests complete:

```
ospreyctl restart relay --grace 45s --drain
```

## Auth service

Alerts for the auth service page the on-call engineer after five minutes of sustained errors. Configuration for the auth service lives in the shared settings repository. The auth service exposes a readiness probe that the orchestrator checks before routing traffic. In this deployment the auth service listens on port 54506. Capacity for the auth service is planned quarterly using the previous peak as a baseline. Operators should review the auth service dashboards after every configuration change.

### Configuration

The table lists the shipped defaults for the auth service.

| Parameter | Default | Notes |
|---|---|---|
| `batch_size` | 806 | Reloaded without restart. |
| `buffer_kb` | 1127KB | Reloaded without restart. |
| `tls_handshake_ms` | 8124ms | Applies per node. |
| `worker_threads` | 2 | Tune together with the retry budget. |
| `backoff_base_ms` | 997ms | Requires a restart to change. |
| `health_interval_s` | 263s | Applies per node. |
| `max_payload_kb` | 7668KB | Reloaded without restart. |
| `timeout_ms` | 25008ms | Lower values fail faster. |

### Troubleshooting

1. Capture a thread dump before restarting anything.
2. Check the recent error rate on the auth service dashboard.
3. Escalate to the owning team if errors persist for fifteen minutes.
4. Drain one replica and watch whether errors follow it.
5. Compare latency against the previous day at the same time.
6. Look for configuration changes merged in the last hour.

### Restart

Restart the auth service with a graceful drain so in-flight requests complete:

```
ospreyctl restart auth --grace 90s --drain
```

## Object store

The object store writes structured logs that include a request identifier and the caller. Configuration for the object store lives in the shared settings repository. Alerts for the object store page the on-call engineer after five minutes of sustained errors. In this deployment the object store listens on port 41230. The object store is deployed as a stateless set of replicas behind the internal load balancer. During maintenance windows the object store keeps serving reads while writes are queued.

### Configuration

The table lists the shipped defaults for the object store.

| Parameter | Default | Notes |
|---|---|---|
| `max_payload_kb` | 16273KB | Set to the vendor recommendation. |
| `health_interval_s` | 151s | Applies per node. |
| `batch_size` | 29 | Requires a restart to change. |
| `idle_timeout_s` | 2288s | Set to the vendor recommendation. |
| `pool_size` | 249 | Raise this under sustained load. |
| `timeout_ms` | 12108ms | Raise this under sustained load. |
| `worker_threads` | 49 | Set to the vendor recommendation. |
| `buffer_kb` | 841KB | Requires a restart to change. |
| `tls_handshake_ms` | 8263ms | Applies per node. |

### Troubleshooting

1. Compare latency against the previous day at the same time.
2. Verify that upstream dependencies report healthy.
3. Capture a thread dump before restarting anything.
4. Drain one replica and watch whether errors follow it.
5. Escalate to the owning team if errors persist for fifteen minutes.

### Restart

Restart the object store with a graceful drain so in-flight requests complete:

```
ospreyctl restart store --grace 10s --drain
```

## Message broker

Configuration for the message broker lives in the shared settings repository. Most incidents involving the message broker are caused by exhausted connection limits. During maintenance windows the message broker keeps serving reads while writes are queued. In this deployment the message broker listens on port 56609. The message broker writes structured logs that include a request identifier and the caller. Alerts for the message broker page the on-call engineer after five minutes of sustained errors.

### Configuration

The table lists the shipped defaults for the message broker.

| Parameter | Default | Notes |
|---|---|---|
| `backoff_base_ms` | 1393ms | Tune together with the retry budget. |
| `max_retries` | 6 | Reloaded without restart. |
| `idle_timeout_s` | 1309s | Shared by all tenants. |
| `timeout_ms` | 2635ms | Shared by all tenants. |
| `buffer_kb` | 1877KB | Shared by all tenants. |
| `flush_interval_ms` | 2777ms | Set to the vendor recommendation. |
| `worker_threads` | 57 | Requires a restart to change. |
| `tls_handshake_ms` | 7654ms | Applies per node. |
| `pool_size` | 237 | Set to the vendor recommendation. |
| `health_interval_s` | 111s | Requires a restart to change. |
| `batch_size` | 676 | Applies per node. |
| `queue_depth` | 6540 | Reloaded without restart. |

### Troubleshooting

1. Compare latency against the previous day at the same time.
2. Look for configuration changes merged in the last hour.
3. Capture a thread dump before restarting anything.
4. Escalate to the owning team if errors persist for fifteen minutes.

### Restart

Restart the message broker with a graceful drain so in-flight requests complete:

```
ospreyctl restart broker --grace 30s --drain
```

## Search indexer

Configuration for the search indexer lives in the shared settings repository. During maintenance windows the search indexer keeps serving reads while writes are queued. The search indexer exposes a readiness probe that the orchestrator checks before routing traffic. In this deployment the search indexer listens on port 23454. Alerts for the search indexer page the on-call engineer after five minutes of sustained errors. Capacity for the search indexer is planned quarterly using the previous peak as a baseline.

### Configuration

The table lists the shipped defaults for the search indexer.

| Parameter | Default | Notes |
|---|---|---|
| `worker_threads` | 46 | Set to the vendor recommendation. |
| `queue_depth` | 31252 | Lower values fail faster. |
| `health_interval_s` | 96s | Shared by all tenants. |
| `max_connections` | 3114 | Applies per node. |
| `batch_size` | 1990 | Raise this under sustained load. |
| `idle_timeout_s` | 432s | Shared by all tenants. |
| `max_retries` | 3 | Shared by all tenants. |
| `pool_size` | 21 | Tune together with the retry budget. |
| `tls_handshake_ms` | 237ms | Shared by all tenants. |
| `buffer_kb` | 973KB | Tune together with the retry budget. |
| `max_payload_kb` | 8882KB | Requires a restart to change. |
| `timeout_ms` | 15464ms | Applies per node. |
| `flush_interval_ms` | 5945ms | Shared by all tenants. |

### Troubleshooting

1. Compare latency against the previous day at the same time.
2. Verify that upstream dependencies report healthy.
3. Look for configuration changes merged in the last hour.
4. Drain one replica and watch whether errors follow it.

### Restart

Restart the search indexer with a graceful drain so in-flight requests complete:

```
ospreyctl restart indexer --grace 45s --drain
```

