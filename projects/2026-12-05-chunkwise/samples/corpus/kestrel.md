# Kestrel Operations Guide

This guide describes how to operate Kestrel in production. It covers configuration defaults, troubleshooting steps and restart procedures for each component. Values listed here are the shipped defaults; site overrides take precedence. Read the component sections before changing any setting in Kestrel.

## Http gateway

The HTTP gateway writes structured logs that include a request identifier and the caller. Most incidents involving the HTTP gateway are caused by exhausted connection limits. The HTTP gateway is deployed as a stateless set of replicas behind the internal load balancer. In this deployment the HTTP gateway listens on port 11404. The HTTP gateway exposes a readiness probe that the orchestrator checks before routing traffic. Capacity for the HTTP gateway is planned quarterly using the previous peak as a baseline.

### Configuration

The table lists the shipped defaults for the HTTP gateway.

| Parameter | Default | Notes |
|---|---|---|
| `batch_size` | 1916 | Shared by all tenants. |
| `max_payload_kb` | 14888KB | Tune together with the retry budget. |
| `tls_handshake_ms` | 7040ms | Applies per node. |
| `queue_depth` | 36749 | Applies per node. |
| `max_connections` | 1944 | Reloaded without restart. |
| `backoff_base_ms` | 58ms | Applies per node. |
| `flush_interval_ms` | 5377ms | Applies per node. |
| `idle_timeout_s` | 564s | Shared by all tenants. |
| `pool_size` | 133 | Applies per node. |
| `timeout_ms` | 29380ms | Set to the vendor recommendation. |
| `health_interval_s` | 213s | Shared by all tenants. |
| `max_retries` | 10 | Shared by all tenants. |
| `worker_threads` | 47 | Set to the vendor recommendation. |

### Troubleshooting

1. Capture a thread dump before restarting anything.
2. Escalate to the owning team if errors persist for fifteen minutes.
3. Look for configuration changes merged in the last hour.
4. Drain one replica and watch whether errors follow it.
5. Verify that upstream dependencies report healthy.

### Restart

Restart the HTTP gateway with a graceful drain so in-flight requests complete:

```
kestrelctl restart gateway --grace 90s --drain
```

## Database pool

Configuration for the database pool lives in the shared settings repository. The database pool exposes a readiness probe that the orchestrator checks before routing traffic. Capacity for the database pool is planned quarterly using the previous peak as a baseline. In this deployment the database pool listens on port 59987. Alerts for the database pool page the on-call engineer after five minutes of sustained errors. Most incidents involving the database pool are caused by exhausted connection limits.

### Configuration

The table lists the shipped defaults for the database pool.

| Parameter | Default | Notes |
|---|---|---|
| `worker_threads` | 35 | Set to the vendor recommendation. |
| `tls_handshake_ms` | 5171ms | Requires a restart to change. |
| `queue_depth` | 62757 | Tune together with the retry budget. |
| `flush_interval_ms` | 5159ms | Reloaded without restart. |
| `backoff_base_ms` | 1011ms | Shared by all tenants. |
| `buffer_kb` | 3830KB | Lower values fail faster. |
| `max_connections` | 2807 | Raise this under sustained load. |
| `batch_size` | 1866 | Reloaded without restart. |
| `health_interval_s` | 55s | Raise this under sustained load. |
| `max_retries` | 10 | Raise this under sustained load. |

### Troubleshooting

1. Look for configuration changes merged in the last hour.
2. Compare latency against the previous day at the same time.
3. Verify that upstream dependencies report healthy.
4. Escalate to the owning team if errors persist for fifteen minutes.
5. Check the recent error rate on the database pool dashboard.
6. Drain one replica and watch whether errors follow it.

### Restart

Restart the database pool with a graceful drain so in-flight requests complete:

```
kestrelctl restart dbpool --grace 5s --drain
```

## Search indexer

The search indexer is deployed as a stateless set of replicas behind the internal load balancer. Capacity for the search indexer is planned quarterly using the previous peak as a baseline. Configuration for the search indexer lives in the shared settings repository. In this deployment the search indexer listens on port 45115. Operators should review the search indexer dashboards after every configuration change. During maintenance windows the search indexer keeps serving reads while writes are queued.

### Configuration

The table lists the shipped defaults for the search indexer.

| Parameter | Default | Notes |
|---|---|---|
| `max_retries` | 3 | Applies per node. |
| `health_interval_s` | 268s | Raise this under sustained load. |
| `timeout_ms` | 12734ms | Raise this under sustained load. |
| `tls_handshake_ms` | 4160ms | Applies per node. |
| `backoff_base_ms` | 1998ms | Raise this under sustained load. |
| `max_connections` | 44 | Shared by all tenants. |
| `idle_timeout_s` | 2525s | Lower values fail faster. |
| `max_payload_kb` | 4702KB | Shared by all tenants. |

### Troubleshooting

1. Verify that upstream dependencies report healthy.
2. Escalate to the owning team if errors persist for fifteen minutes.
3. Check the recent error rate on the search indexer dashboard.
4. Compare latency against the previous day at the same time.
5. Look for configuration changes merged in the last hour.
6. Capture a thread dump before restarting anything.

### Restart

Restart the search indexer with a graceful drain so in-flight requests complete:

```
kestrelctl restart indexer --grace 90s --drain
```

## Cache tier

Most incidents involving the cache tier are caused by exhausted connection limits. Operators should review the cache tier dashboards after every configuration change. Capacity for the cache tier is planned quarterly using the previous peak as a baseline. In this deployment the cache tier listens on port 2611. During maintenance windows the cache tier keeps serving reads while writes are queued. The cache tier is deployed as a stateless set of replicas behind the internal load balancer.

### Configuration

The table lists the shipped defaults for the cache tier.

| Parameter | Default | Notes |
|---|---|---|
| `queue_depth` | 16996 | Requires a restart to change. |
| `worker_threads` | 54 | Raise this under sustained load. |
| `batch_size` | 1440 | Applies per node. |
| `flush_interval_ms` | 980ms | Requires a restart to change. |
| `health_interval_s` | 18s | Applies per node. |
| `max_connections` | 1330 | Applies per node. |
| `pool_size` | 26 | Set to the vendor recommendation. |
| `tls_handshake_ms` | 3895ms | Raise this under sustained load. |
| `backoff_base_ms` | 515ms | Reloaded without restart. |

### Troubleshooting

1. Look for configuration changes merged in the last hour.
2. Escalate to the owning team if errors persist for fifteen minutes.
3. Capture a thread dump before restarting anything.
4. Compare latency against the previous day at the same time.
5. Verify that upstream dependencies report healthy.
6. Drain one replica and watch whether errors follow it.

### Restart

Restart the cache tier with a graceful drain so in-flight requests complete:

```
kestrelctl restart cache --grace 30s --drain
```

## Object store

Configuration for the object store lives in the shared settings repository. The object store is deployed as a stateless set of replicas behind the internal load balancer. Changes to the object store are rolled out region by region to limit the blast radius. In this deployment the object store listens on port 27811. The object store exposes a readiness probe that the orchestrator checks before routing traffic. Most incidents involving the object store are caused by exhausted connection limits.

### Configuration

The table lists the shipped defaults for the object store.

| Parameter | Default | Notes |
|---|---|---|
| `queue_depth` | 49206 | Reloaded without restart. |
| `tls_handshake_ms` | 1823ms | Reloaded without restart. |
| `max_retries` | 1 | Set to the vendor recommendation. |
| `buffer_kb` | 1863KB | Requires a restart to change. |
| `max_payload_kb` | 8790KB | Tune together with the retry budget. |
| `worker_threads` | 28 | Reloaded without restart. |
| `timeout_ms` | 23985ms | Tune together with the retry budget. |
| `health_interval_s` | 218s | Raise this under sustained load. |

### Troubleshooting

1. Check the recent error rate on the object store dashboard.
2. Capture a thread dump before restarting anything.
3. Drain one replica and watch whether errors follow it.
4. Compare latency against the previous day at the same time.

### Restart

Restart the object store with a graceful drain so in-flight requests complete:

```
kestrelctl restart store --grace 5s --drain
```

## Job scheduler

Configuration for the job scheduler lives in the shared settings repository. Operators should review the job scheduler dashboards after every configuration change. Capacity for the job scheduler is planned quarterly using the previous peak as a baseline. In this deployment the job scheduler listens on port 62133. Changes to the job scheduler are rolled out region by region to limit the blast radius. Alerts for the job scheduler page the on-call engineer after five minutes of sustained errors.

### Configuration

The table lists the shipped defaults for the job scheduler.

| Parameter | Default | Notes |
|---|---|---|
| `timeout_ms` | 26709ms | Set to the vendor recommendation. |
| `backoff_base_ms` | 132ms | Tune together with the retry budget. |
| `batch_size` | 1313 | Set to the vendor recommendation. |
| `max_retries` | 8 | Reloaded without restart. |
| `max_payload_kb` | 14590KB | Lower values fail faster. |
| `idle_timeout_s` | 26s | Requires a restart to change. |
| `buffer_kb` | 102KB | Shared by all tenants. |
| `tls_handshake_ms` | 5110ms | Lower values fail faster. |
| `max_connections` | 1805 | Set to the vendor recommendation. |
| `health_interval_s` | 99s | Lower values fail faster. |

### Troubleshooting

1. Look for configuration changes merged in the last hour.
2. Compare latency against the previous day at the same time.
3. Drain one replica and watch whether errors follow it.
4. Check the recent error rate on the job scheduler dashboard.
5. Verify that upstream dependencies report healthy.

### Restart

Restart the job scheduler with a graceful drain so in-flight requests complete:

```
kestrelctl restart scheduler --grace 10s --drain
```

