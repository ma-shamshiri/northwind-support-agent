# Timeline (UTC), game day 2026-11-23-pod-crash

- 00:35:43 load started: 20 customers for 600 s (evals/load/run.sh)
- 00:36:43 steady state checked by the load test's first minute; fault: 4 s latency on appointments.book
200 {"target":"appointments.book","mode":"latency","latency_ms":4000,"status_code":503,"retry_after_seconds":null,"rate":1.0,"count":null,"seed":0,"name":"slow-bookings","remaining":null,"fired":0}
- 00:37:14 kill 1: SIGKILL to the api process of api-665f49d76d-l82fp (container e28bfc753590, node pid 159432)
- 00:38:14 kill 2: SIGKILL to the api process of api-665f49d76d-l82fp (container dc0f23e004ae, node pid 187258)
- 00:39:14 kill 3: SIGKILL to the api process of api-665f49d76d-l82fp (container fa5f27360787, node pid 188771)
- 00:40:15 kill 4: SIGKILL to the api process of api-665f49d76d-l82fp (container 2ae985b5feb4, node pid 190373)
- 00:41:15 kill 5: SIGKILL to the api process of api-665f49d76d-l82fp (container 9b3a43db960a, node pid 192136)
- 00:42:15 kill 6 not made: the script found no running api container on the pod it picked (crictl: "prefix can't be empty"), because api-665f49d76d-l82fp was in CrashLoopBackOff after five kills; the script exited here without clearing the fault
- 00:45:43 load finished (Locust log; locust exited 1 because of the failed requests listed in summary.md)
- 00:47 the recorder and report finished
- 13:18 the next morning (laptop asleep overnight; nothing else ran): steps the script did not reach made by hand, below
- 13:18:37 fault cleared by hand (it had stayed set since 00:36:43; fired 182 times, all during the run)
204
- 13:18:37 integrity check since 2026-11-23T00:35:43Z
- 13:18:38 integrity check passed
