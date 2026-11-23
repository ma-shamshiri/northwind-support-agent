# Timeline (UTC), game day 2026-11-22-pod-loss

- 00:07:21 load started: 20 customers for 600 s (evals/load/run.sh)
- 00:08:21 steady state checked by the load test's first minute; fault: 4 s latency on appointments.book
200 {"target":"appointments.book","mode":"latency","latency_ms":4000,"status_code":503,"retry_after_seconds":null,"rate":1.0,"count":null,"seed":0,"name":"slow-bookings","remaining":null,"fired":0}
- 00:08:51 kill 1: kubectl delete pod api-665f49d76d-9gfb6 --grace-period=0 --force
- 00:09:52 kill 2: kubectl delete pod api-665f49d76d-7cdsp --grace-period=0 --force
- 00:10:52 kill 3: kubectl delete pod api-665f49d76d-274hn --grace-period=0 --force
- 00:11:52 kill 4: kubectl delete pod api-665f49d76d-5jrbj --grace-period=0 --force
- 00:12:52 kill 5: kubectl delete pod api-665f49d76d-ks87w --grace-period=0 --force
- 00:13:52 kill 6: kubectl delete pod api-665f49d76d-hb5h5 --grace-period=0 --force
- 00:14:52 fault cleared
204
- 00:19:21 load finished
- 00:20:21 integrity check since 2026-11-23T00:07:21Z
- 00:20:22 integrity check passed
