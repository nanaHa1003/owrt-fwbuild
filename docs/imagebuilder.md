# Sharing ImageBuilder downloads

The 25.12.6 indexes list roughly 551 MiB for Filogic and 49 MiB for Rockchip.
These are estimates from published sizes, not runner timings.

| Strategy | Cold and warm behavior | Trade-offs |
| --- | --- | --- |
| Independent jobs with exact caches | Concurrent cold misses can each fetch the same archive. Warm jobs each restore it. | Parallel and isolated, with minimal orchestration. |
| Prepare once per distinct input | One cold download per builder in normal operation. Workers restore an exact cache or download a run artifact. | Adds a dependency and GitHub transfer, but retains independent builds and retries. A shared input failure affects its consumers. |
| Sequential jobs per target | One transfer per target, including on a cache hit. | Serializes devices, couples logs and failures, and complicates independent retries. |

Use parallel preparation for distinct inputs and exact cache distribution. This
avoids racing two large Filogic fetches. A run artifact would add a second
upload on warm runs. Reassess with hosted measurements. Keep package downloads
isolated because feed contents, package signatures and kernel ABI can change.

The plan groups profiles by target and upstream version or snapshot channel.
Each preparation job authenticates the index and archive checksum, restores
or fetches the archive, then uploads only the signed metadata as a pin named
for the builder within the run. Retrying an individual build can reuse that
pin. Rerunning preparation replaces it. Builds verify the pin and archive
again. Preview and publication verify the pin against each build record and
require a complete set of firmware from the current attempt. Cache keys
include the ref, builder and signed archive SHA256. PR caches cannot seed
main. A cache miss or corruption falls back to that exact signed digest.
Concurrent workflows may each fetch on a cold miss. A rotated archive, lost
pin or failed signature requires a fresh run. Each runner extracts locally.

To measure, compare two successful stable PR runs on the same PR ref and
builder digests. Use job timestamps for wall time. Count the verified download
lines and sum upstream archive bytes across preparation and device logs.
Record cache hits, restored and saved sizes from the cache steps and pin
sizes from artifact logs separately. Exclude firmware uploads and package
feeds. Do not dispatch snapshots for measurements.
