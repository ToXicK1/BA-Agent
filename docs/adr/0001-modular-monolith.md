# 0001 Modular monolith with a database-leased worker
Status: accepted

One codebase, two processes, one database. Runs and document jobs are rows leased by the worker. This gives durability and resume without a broker. Extract a service only if agent throughput must scale separately from the API; the job tables already form that boundary.
