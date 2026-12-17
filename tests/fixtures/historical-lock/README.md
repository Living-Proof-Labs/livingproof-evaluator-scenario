<!-- SPDX-License-Identifier: Apache-2.0 -->

# Historical nominal verification lock

`source.lock.json` is a byte-for-byte copy of the historical lock identified
by `generator.lock_nominal_pins.lock` in
[the recording's provenance](../sim-v3.8.1-g1-playground/PROVENANCE.json).
The provenance records the original Living Proof Labs repository, commit,
path and SHA-256, and the offline test checks that digest.

The lock is licensed under the repository's Apache-2.0 license. These are
nominal settings from the historical lock, not the actual robot and runner
builds that produced the recorded evidence. Those are listed independently
in the recording's provenance.
