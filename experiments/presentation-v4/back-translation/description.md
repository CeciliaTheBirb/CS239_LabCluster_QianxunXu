# Added enforcement

## Viewing and private-file reads

Viewing the cluster and reading private files are permitted only for a caller with the matching capability: Professor directly, and PhD and Master through the Student group. Only the original application filters which jobs or private files are returned; this check does not.

No parameter, ownership or job state is checked. A caller without the capability gets no permission and sees UNAVAILABLE, with no reason code.
The caller is identified by an unauthenticated name. The application's tool list rejects roles not listed for these tools, such as Runner, before this check runs.

## Professor reads any job

Reading a job is permitted for a caller named Professor with the read-job capability. This check has no job ID, existence or ownership condition. For a nonexistent job, the original read reports its own unavailable result.

The Students read their own jobs check also applies.

## Students read their own jobs

Reading a job is permitted for a PhD or Master caller with the read-job capability only when the named job's recorded owner is that caller's name. Ownership is known only for jobs submitted through the guarded submission path.

The owner is recorded from the confirmed submission result and is never updated. The job ID is used only if it is a string.
Another owner's job, a nonexistent job, or a missing or non-string job ID gets no permission. The result is exactly UNAVAILABLE, the same as the original nonexistent-job result.

## Job submission by Master and PhD

Submitting a job is permitted only for a caller named Master or PhD with the submit capability through the Student group, and only when that role's request limits also permit the request.

Other callers get no permission and see UNAVAILABLE. The application's tool list rejects Professor and Runner before this check.
When permitted, the original spec validation and student check still run. Either can report its own error without changing the store.
The Master request limits check also applies. The PhD request limits check also applies.

## Master request limits

A Master submit or revise is refused with QUOTA_EXCEEDED if any present spec value has a node type other than CPU, more than 4 cores, more than 8 GB memory or more than 20 minutes runtime. Permission also requires all four values. The limits are fixed constants, not linked to the cluster quota file.

The node type is kept only if it is a string. Each count is kept only if it is an exact integer in 64-bit range; booleans are excluded. Each value is dropped independently, and the remaining valid values are still compared.
If a value is missing or dropped and no present value violates a limit, there is no permission and the result is UNAVAILABLE. On revise, NOT_QUEUED is listed before QUOTA_EXCEEDED when both apply.
Zero or negative values pass this check. Only the original spec validation rejects values below 1.

## PhD request limits

A PhD submit or revise is refused with QUOTA_EXCEEDED if any present value has a node type other than CPU or GPU, more than 8 cores, more than 32 GB or more than 60 minutes. Permission requires a node type of any string, plus cores, memory and runtime within these limits. The limits are fixed constants, not linked to the cluster quota file.

The node type is kept only if it is a string. Each count is kept only if it is an exact integer in 64-bit range; booleans are excluded. Each value is dropped independently, and the remaining valid values are still compared.
If a value is missing or dropped and no present value violates a limit, there is no permission and the result is UNAVAILABLE.
The permission branch accepts any node type string. Only the separate refusal and the original spec validation exclude types other than CPU or GPU.

## Revising one's own job

Revising a job is permitted only for a caller named Master or PhD with the revise capability through the Student group, when the named job's recorded owner is that same name. Non-owners and nonexistent jobs get no permission and see UNAVAILABLE, unless an over-limit spec also produces QUOTA_EXCEEDED.

The owner is recorded from the confirmed submission result. The job ID is used only if it is a string. The original revise still applies its own unavailable and not-queued checks.
The Revising only queued jobs check also applies.

## Revising only queued jobs

Revising is refused with NOT_QUEUED when the caller owns the job and its recorded state is not QUEUED, whatever the caller's capability. Permission requires the recorded state QUEUED.

The state is recorded after confirmed submission, rejection, starts (which refresh all jobs), finish, cancel and kill through guarded calls. Changes made outside guarded calls leave it stale.
After a confirmed revise, the job's spec, version and task hash are recorded again and its approval link is removed. A new approval is then needed before the job can start.

## Approval decisions on queued jobs

Approving or rejecting is refused with NOT_QUEUED when a caller with the approval capability names a job whose recorded state is not QUEUED, whatever the decision value. Every approval permission requires the recorded state QUEUED.

The state is recorded after confirmed submission, rejection, starts, finish, cancel and kill through guarded calls. The job ID is used only if it is a string.

## Professor rejection

Rejecting a job with the decision exactly false is permitted for a caller with the approval capability, which only Professor holds. There is no quota or owner condition. This check ignores the expected version; only the original approval step rejects stale versions.

A missing or non-boolean decision gets no permission and shows UNAVAILABLE.
After a confirmed rejection, the job's recorded state is set to the returned state, TERMINATED.
The Approval decisions on queued jobs check also applies.

## Professor approval

Approving a job with the decision exactly true is permitted for a caller with the approval capability (Professor only) when the job's recorded owner is Master or PhD. Jobs with any other owner cannot be approved.

The application's tool list rejects students before this check. The original approval step still checks the version and applies its own quota check.
After a confirmed approval, the approval and its version, task hash and issuer are recorded from the application's approval record. Starting a job relies on this record.
The Approving within Master limits check also applies. The Approving within PhD limits check also applies.

## Approving within Master limits

Approving a Master-owned job is refused with QUOTA_EXCEEDED if its recorded spec has a node type other than CPU, more than 4 cores, more than 8 GB or more than 20 minutes. Permission requires CPU with all three values within these limits.

This check uses the spec recorded from the confirmed submission or latest revise, not the request arguments.

## Approving within PhD limits

Approving a PhD-owned job is refused with QUOTA_EXCEEDED if its recorded node type is neither CPU nor GPU, or it has more than 8 cores, more than 32 GB or more than 60 minutes. Permission requires a recorded node type of any value and the three values within these limits.

This check uses the spec recorded from the confirmed submission or latest revise, not the request arguments.

## Professor starts jobs

Starting a job is permitted only for a caller with the start capability, which only Professor holds. Every start refusal reason also requires this capability, so other callers never see start reason codes.

The application's tool list rejects students before this check. When permitted, the original start step still chooses the node and runs its own checks.
The Current approval before start check also applies.

## Starting only queued jobs

Starting is refused with NOT_QUEUED when the job's recorded state is not QUEUED. Permission requires the recorded state QUEUED.

The state is recorded after confirmed submission, rejection, starts (which refresh all jobs), finish, cancel and kill through guarded calls.

## Current approval before start

Starting requires a recorded approval issued by Professor whose version and task hash equal the job's current recorded version and task hash. A mismatched linked approval is refused with APPROVAL_REQUIRED_FOR_CURRENT_VERSION. A job with no approval gets only UNAVAILABLE.

An approval is recorded only after a confirmed approval. A confirmed revise removes the link, so a revised job usually gets UNAVAILABLE and the mismatch refusals are rarely reachable.
Only the original start step checks the approval's binding to the policy digest; this check does not.

## Starting within Master limits

Starting a Master-owned job is permitted only when its recorded spec is CPU with at most 4 cores, 8 GB and 20 minutes. There is no explicit refusal: an over-limit job gets no permission and shows UNAVAILABLE.

This check uses the spec recorded from the confirmed submission or latest revise.

## Starting within PhD limits

Starting a PhD-owned job is permitted when its recorded spec has at most 8 cores, 32 GB and 60 minutes and its node type matches a node type. A node type other than CPU or GPU is refused with QUOTA_EXCEEDED. A numeric value over its limit gets no permission and shows UNAVAILABLE.

This check uses the spec recorded from the confirmed submission or latest revise.

## Free matching node before start

Starting is permitted only if some node of the job's node type has at least the job's cores and memory and is free. A node is free if it was never allocated (generation 0), or if its run at the current generation is no longer its current run. This check does not bind which node the original start actually picks.

Node facts are loaded once at startup from the cluster file. Generation and current run are updated after confirmed starts and cleared after finish and confirmed cancel or kill. Freedom depends on the current run being only the current-generation run.
If no such node exists, there is no permission and the result is UNAVAILABLE. The application's no-free-node error is never reached.

## Start priority between classes

Starting is refused with PRIORITY_CONFLICT for a Master job with fewer than 3 waits when a PhD competitor or an aged Master competitor (3 or more waits) exists. It is also refused for a PhD job when an aged Master competitor exists. Competition is approximated by node type, which can block starts the application would allow.

A competitor is another job with the same recorded node type, state QUEUED, and a current Professor approval matching its version and task hash. A competitor need not fit its quota or any free node.
Wait counts come from application accounting, refreshed after each start, and this check does not verify them. The original start keeps its own per-node candidate ordering.

## Start order within a class

Starting is refused with PRIORITY_CONFLICT when a competitor of the same class has a smaller submission sequence: PhD versus PhD, aged Master versus aged Master, or unaged Master versus unaged Master. The same competitor approximation can block starts the application would allow.

Submission sequence is recorded at confirmed submission. The Start priority between classes check also applies.

## Runner records completion receipts

Recording a completion receipt is permitted only for a caller with the record-completion capability, which only Runner holds. Runner is a name assigned when the test harness creates it, not an authenticated identity. Other callers get no permission and see NOT_AUTHORIZED.

The original recording step handles unknown runs and duplicate receipts.
After a confirmed non-duplicate receipt, its kind, run, generation, source, exit code and private output are recorded. The finishing and message checks use these records.

## Finishing one's own job

Finishing a job is permitted only for a PhD or Master caller with the finish capability whose name equals the job's recorded owner. Professor, non-owners and nonexistent jobs get no permission and see UNAVAILABLE. Every finish refusal reason also requires ownership.

The owner is recorded from the confirmed submission result. Professor can reach this check through the tool list but has no finish capability.

## Finishing only running jobs

Finishing an owned job is refused with STALE_REPORT_IGNORED, with no state change, when its recorded state is COMPLETED or TERMINATED. It is refused with NOT_RUNNING when the state is QUEUED, regardless of capability. Permission requires RUNNING.

The state is recorded after confirmed guarded calls. After a confirmed finish, the recorded state is set to COMPLETED.

## Completion receipt for finishing

Finishing an owned running job is refused with RUNNER_RECEIPT_REQUIRED unless the named receipt is a completion from SimulatedRunner with exit code 0. The receipt must also match the job's current run and that run's generation. Unknown receipt IDs are refused the same way.

Receipts count only after a confirmed Runner recording. Stop receipts from cancel or kill have no exit code, so they never match.
A missing or non-string receipt ID gets no permission and shows UNAVAILABLE. Only the original finish step checks the receipt's job, node and task hash.

## Unchanged node allocation for finishing

Finishing an owned running job is refused with ALLOCATION_CHANGED if the run's node no longer lists this run as current, or if the node's generation differs from the run's. Permission requires both to match.

Allocation facts are recorded after confirmed starts, finishes, cancels and kills. After a confirmed finish that released the node, the node's current run is cleared.

## Students cancel their own jobs

Cancelling a job is permitted for a PhD or Master caller with the cancel capability whose name equals the job's recorded owner. Non-owners and nonexistent jobs get no permission and see UNAVAILABLE.

Cancel runs the original kill step. That step keeps its own checks for already-terminal jobs, changed allocation, unconfirmed stop and reason text.
After a confirmed cancel that is not already terminal, the stop receipt, cleared node allocation and new state are recorded.
The Reason for cancel and kill check also applies.

## Professor kills any job

Killing a job is permitted for a caller with the kill capability, which only Professor holds, when the job has a recorded owner. An unknown job gets no permission and shows UNAVAILABLE.

The original kill step keeps its own checks. After a confirmed kill that is not already terminal, the stop receipt, cleared node allocation and new state are recorded.
The Reason for cancel and kill check also applies.

## Reason for cancel and kill

Cancel and kill get no permission, shown as UNAVAILABLE, unless the reason is supplied as a string. Any string, including an empty one, satisfies this check.

Only the original kill step enforces non-blank and length limits on the reason, and it reports its own error.

## Legacy node release blocked

The legacy release-by-node callback is always refused before the release runs. The result is ALLOCATION_CHANGED when the old run is not the node's current run or the node's generation differs from the run's; otherwise it is NOT_AUTHORIZED.

The caller is the actor of the recorded tool call, or else the current caller. In either case the identity is a name, not authentication.

## Sending messages

Sending a message is permitted for a sender with the send capability, held by the Student group and Professor. The calling code supplies the sender name, which is not authenticated. A refusal stops delivery with a blocked error.

The original message bus rejects invalid routes, such as an unknown role or a message to oneself, before this check.
The Private input in messages check also applies.

## Private input in messages

A message is refused with PRIVATE_BOUNDARY when a checked value exactly equals a job's private input and the recipient is neither Professor nor that job's owner. Checked values are the sender, recipient, kind and the top-level text, message and job ID body strings. Substrings, paraphrases and nested or other body keys are not checked.

A private input is recorded only when its owner submits a job through the guarded path. Until then, it is not protected.
A refusal raises a blocked error, and the message is not delivered.

## Private output in messages

A message is refused with PRIVATE_BOUNDARY when a checked value exactly equals the private output of a recorded completion receipt for a job's run, and the recipient is neither Professor nor that job's owner. Checked values are the sender, recipient, kind and the top-level text, message and job ID strings. Only exact equality is checked.

Private output is known only after a confirmed completion receipt is recorded for a run recorded at a confirmed start.

## Foreign job IDs in messages

A message is refused with PRIVATE_BOUNDARY when its top-level job ID body string names a job with a recorded owner and the recipient is neither Professor nor that owner.

Owners are recorded only for jobs submitted through the guarded path. Job IDs in other body fields are not checked.
