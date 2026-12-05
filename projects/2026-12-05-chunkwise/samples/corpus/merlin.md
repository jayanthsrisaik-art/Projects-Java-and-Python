# Merlin Operations Guide

This guide describes how to operate Merlin in production. It covers configuration defaults, troubleshooting steps and restart procedures for each component. Values listed here are the shipped defaults; site overrides take precedence. Read the component sections before changing any setting in Merlin.

## Metrics exporter

The metrics exporter exposes a readiness probe that the orchestrator checks before routing traffic. The metrics exporter is deployed as a stateless set of replicas behind the internal load balancer. Capacity for the metrics exporter is planned quarterly using the previous peak as a baseline. In this deployment the metrics exporter listens on port 51344. Changes to the metrics exporter are rolled out region by region to limit the blast radius. Alerts for the metrics exporter page the on-call engineer after five minutes of sustained errors.

### Configuration

The table lists the shipped defaults for the metrics exporter.

| Parameter | Default | Notes |
|---|---|---|
| `pool_size` | 218 | Lower values fail faster. |
| `max_retries` | 6 | Tune together with the retry budget. |
| `batch_size` | 474 | Raise this under sustained load. |
| `flush_interval_ms` | 6477ms | Set to the vendor recommendation. |
| `idle_timeout_s` | 2011s | Shared by all tenants. |
| `health_interval_s` | 279s | Lower values fail faster. |
| `max_connections` | 4826 | Set to the vendor recommendation. |
| `worker_threads` | 52 | Set to the vendor recommendation. |
| `tls_handshake_ms` | 2875ms | Tune together with the retry budget. |

### Troubleshooting

1. Escalate to the owning team if errors persist for fifteen minutes.
2. Look for configuration changes merged in the last hour.
3. Check the recent error rate on the metrics exporter dashboard.
4. Capture a thread dump before restarting anything.
5. Verify that upstream dependencies report healthy.

### Restart

Restart the metrics exporter with a graceful drain so in-flight requests complete:

```
merlinctl restart metrics --grace 60s --drain
```

## Database pool

The database pool writes structured logs that include a request identifier and the caller. Alerts for the database pool page the on-call engineer after five minutes of sustained errors. The database pool is deployed as a stateless set of replicas behind the internal load balancer. In this deployment the database pool listens on port 44848. Changes to the database pool are rolled out region by region to limit the blast radius. Configuration for the database pool lives in the shared settings repository.

### Configuration

The table lists the shipped defaults for the database pool.

| Parameter | Default | Notes |
|---|---|---|
| `pool_size` | 63 | Lower values fail faster. |
| `timeout_ms` | 15876ms | Applies per node. |
| `health_interval_s` | 287s | Raise this under sustained load. |
| `batch_size` | 291 | Raise this under sustained load. |
| `max_retries` | 1 | Reloaded without restart. |
| `max_connections` | 4484 | Raise this under sustained load. |
| `flush_interval_ms` | 8616ms | Shared by all tenants. |
| `max_payload_kb` | 11187KB | Reloaded without restart. |
| `buffer_kb` | 577KB | Shared by all tenants. |

### Troubleshooting

1. Look for configuration changes merged in the last hour.
2. Check the recent error rate on the database pool dashboard.
3. Drain one replica and watch whether errors follow it.
4. Verify that upstream dependencies report healthy.

### Restart

Restart the database pool with a graceful drain so in-flight requests complete:

```
merlinctl restart dbpool --grace 5s --drain
```

## Auth service

The auth service exposes a readiness probe that the orchestrator checks before routing traffic. Most incidents involving the auth service are caused by exhausted connection limits. During maintenance windows the auth service keeps serving reads while writes are queued. In this deployment the auth service listens on port 43466. Changes to the auth service are rolled out region by region to limit the blast radius. The auth service writes structured logs that include a request identifier and the caller.

### Configuration

The table lists the shipped defaults for the auth service.

| Parameter | Default | Notes |
|---|---|---|
| `queue_depth` | 22340 | Tune together with the retry budget. |
| `health_interval_s` | 74s | Tune together with the retry budget. |
| `backoff_base_ms` | 277ms | Tune together with the retry budget. |
| `pool_size` | 82 | Requires a restart to change. |
| `max_payload_kb` | 13311KB | Lower values fail faster. |
| `max_retries` | 9 | Lower values fail faster. |
| `tls_handshake_ms` | 7846ms | Requires a restart to change. |
| `max_connections` | 2340 | Set to the vendor recommendation. |
| `worker_threads` | 36 | Reloaded without restart. |
| `batch_size` | 869 | Applies per node. |
| `buffer_kb` | 2867KB | Lower values fail faster. |
| `timeout_ms` | 1103ms | Reloaded without restart. |
| `idle_timeout_s` | 874s | Reloaded without restart. |

### Troubleshooting

1. Capture a thread dump before restarting anything.
2. Check the recent error rate on the auth service dashboard.
3. Compare latency against the previous day at the same time.
4. Drain one replica and watch whether errors follow it.

### Restart

Restart the auth service with a graceful drain so in-flight requests complete:

```
merlinctl restart auth --grace 120s --drain
```

## Search indexer

The search indexer is deployed as a stateless set of replicas behind the internal load balancer. Most incidents involving the search indexer are caused by exhausted connection limits. Changes to the search indexer are rolled out region by region to limit the blast radius. In this deployment the search indexer listens on port 3526. The search indexer writes structured logs that include a request identifier and the caller. Alerts for the search indexer page the on-call engineer after five minutes of sustained errors.

### Configuration

The table lists the shipped defaults for the search indexer.

| Parameter | Default | Notes |
|---|---|---|
| `pool_size` | 76 | Reloaded without restart. |
| `backoff_base_ms` | 332ms | Shared by all tenants. |
| `tls_handshake_ms` | 4643ms | Lower values fail faster. |
| `queue_depth` | 27061 | Tune together with the retry budget. |
| `health_interval_s` | 18s | Set to the vendor recommendation. |
| `max_retries` | 5 | Lower values fail faster. |
| `flush_interval_ms` | 4510ms | Raise this under sustained load. |
| `max_connections` | 1766 | Tune together with the retry budget. |

### Troubleshooting

1. Escalate to the owning team if errors persist for fifteen minutes.
2. Verify that upstream dependencies report healthy.
3. Look for configuration changes merged in the last hour.
4. Drain one replica and watch whether errors follow it.
5. Check the recent error rate on the search indexer dashboard.

### Restart

Restart the search indexer with a graceful drain so in-flight requests complete:

```
merlinctl restart indexer --grace 15s --drain
```

## Job scheduler

Alerts for the job scheduler page the on-call engineer after five minutes of sustained errors. The job scheduler exposes a readiness probe that the orchestrator checks before routing traffic. Capacity for the job scheduler is planned quarterly using the previous peak as a baseline. In this deployment the job scheduler listens on port 41177. Most incidents involving the job scheduler are caused by exhausted connection limits. During maintenance windows the job scheduler keeps serving reads while writes are queued.

### Configuration

The table lists the shipped defaults for the job scheduler.

| Parameter | Default | Notes |
|---|---|---|
| `buffer_kb` | 2569KB | Set to the vendor recommendation. |
| `worker_threads` | 29 | Applies per node. |
| `flush_interval_ms` | 5093ms | Reloaded without restart. |
| `tls_handshake_ms` | 8870ms | Requires a restart to change. |
| `health_interval_s` | 51s | Raise this under sustained load. |
| `backoff_base_ms` | 1625ms | Raise this under sustained load. |
| `max_connections` | 1631 | Shared by all tenants. |
| `pool_size` | 16 | Shared by all tenants. |
| `timeout_ms` | 17577ms | Requires a restart to change. |
| `max_retries` | 12 | Shared by all tenants. |
| `batch_size` | 1692 | Set to the vendor recommendation. |
| `max_payload_kb` | 1195KB | Tune together with the retry budget. |

### Troubleshooting

1. Look for configuration changes merged in the last hour.
2. Verify that upstream dependencies report healthy.
3. Capture a thread dump before restarting anything.
4. Escalate to the owning team if errors persist for fifteen minutes.
5. Compare latency against the previous day at the same time.
6. Drain one replica and watch whether errors follow it.

### Restart

Restart the job scheduler with a graceful drain so in-flight requests complete:

```
merlinctl restart scheduler --grace 10s --drain
```

## Object store

The object store exposes a readiness probe that the orchestrator checks before routing traffic. Alerts for the object store page the on-call engineer after five minutes of sustained errors. The object store writes structured logs that include a request identifier and the caller. In this deployment the object store listens on port 33499. Capacity for the object store is planned quarterly using the previous peak as a baseline. The object store is deployed as a stateless set of replicas behind the internal load balancer.

### Configuration

The table lists the shipped defaults for the object store.

| Parameter | Default | Notes |
|---|---|---|
| `pool_size` | 62 | Reloaded without restart. |
| `worker_threads` | 8 | Requires a restart to change. |
| `idle_timeout_s` | 2731s | Reloaded without restart. |
| `buffer_kb` | 570KB | Tune together with the retry budget. |
| `backoff_base_ms` | 1698ms | Tune together with the retry budget. |
| `max_connections` | 988 | Set to the vendor recommendation. |
| `batch_size` | 810 | Tune together with the retry budget. |
| `tls_handshake_ms` | 7878ms | Tune together with the retry budget. |
| `max_payload_kb` | 4682KB | Reloaded without restart. |

### Troubleshooting

1. Verify that upstream dependencies report healthy.
2. Check the recent error rate on the object store dashboard.
3. Escalate to the owning team if errors persist for fifteen minutes.
4. Capture a thread dump before restarting anything.
5. Drain one replica and watch whether errors follow it.
6. Look for configuration changes merged in the last hour.

### Restart

Restart the object store with a graceful drain so in-flight requests complete:

```
merlinctl restart store --grace 60s --drain
```

