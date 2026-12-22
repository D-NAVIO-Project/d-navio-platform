# Topic Access

Which component may publish to and read which Kafka topic. The list is
`kafka.access` in [values.yaml](../../helm/dnavio-platform/values.yaml), one entry per
component identity:

```yaml
- client: svc-xyz
  publish: [dnavio.xyz.faults.detected]
  read: [dnavio.dml.telemetry.normalized]
  groups: [xyz-*]            # the group ids of its readers; * = starts with
```

On every deploy, a setup job makes Kafka match the list. Taking a line out takes the
right away, and rules made by hand in Kafka are removed.

## The three modes

| `kafka.access.mode` | What it means | Now in |
|---|---|---|
| `protected` | Only the topics under `protected` follow the list. Every component may use all the others | pilot |
| `rules` | Every topic and group in the list follows it. What is not in the list stays open | dev |
| `strict` | What is not in the list is refused, and components cannot create topics | – |

The plan is to move each environment one step at a time: `rules` in dev, then in pilot,
then `strict` in both. Changing to or from `strict` restarts Kafka. Going from
`protected` to `rules`, or back, does not cut anyone off: a topic is closed only when all
of its rules are there. So if the rules cause trouble, set the mode back and deploy.

## Who may do what

| Topic | Publishes | Reads |
|---|---|---|
| `dnavio.dml.telemetry.raw` | `svc-dml` | `svc-dml` |
| `dnavio.dml.telemetry.normalized` | `svc-dml` | `svc-frs`, `svc-test-producer` |
| `dnavio.dml.deadletter` | `svc-dml` | – |
| `dnavio.frs.failures.reported` | `svc-frs` | `svc-frs`, `svc-test-producer` |
| `dnavio.frs.hydra.probability-update` | `svc-frs` | – (HYDRA, when it joins) |
| `dnavio.hydra.riskscores` | – (HYDRA, when it joins) | `svc-frs` |
| `dnavio.frs.incidents.cyber` | – (Cybersecurity toolkit, when it joins) | `svc-frs` |
| `dnavio.ops.admin-audit` | `svc-admin` | `svc-admin` |
| `dnavio.test.*` | every component | every component |

The T4.2 part follows its component specifications (DML, FRS). `svc-test-producer` is
NTUA's reference component, used by the demo. The platform's own tooling
(`dnavio-api`) may do everything.

**The test area.** Any component may publish to and read `dnavio.test.connection`, with a
group id that starts with `test-`, to check its connection. Messages are deleted after a
day. Never put real data there: everyone can read it.

## Adding a component

1. Take the topics and group ids from its onboarding request. Reading someone else's
   topic needs the agreement of the topic's owner.
2. Add its entry to `components`, and new topics to `kafka.topics`, also in
   `values-pilot.yaml`.
3. Merge. A topic name that does not exist stops the deploy.

A component that is refused sees `TOPIC_AUTHORIZATION_FAILED` or
`GROUP_AUTHORIZATION_FAILED`. Kafka's log names who and what:

```bash
kubectl logs -n dnavio-dev deploy/kafka --since=1h | grep "is Denied"
```

## What it does not do

The rules are per topic, not per vessel. Whoever may read
`dnavio.dml.telemetry.normalized` sees the telemetry of all vessels on it, Danaos's and
Columbia's alike. To keep pilots' data apart, each pilot would need its own topics.
