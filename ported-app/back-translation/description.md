# Added enforcement

## View and private reads by capability

Records: Reads the caller name bound by Tools.call when view or read_private is called, before the call runs. Nothing is recorded. Capabilities are static, held directly or inherited through the Student group.

Rules: Allow view or read_private when the caller has that cluster capability. Professor holds both; PhD and Master inherit them from Student. No parameters, ownership or job state are checked. Without the capability there is no Allow, and the caller gets UNAVAILABLE with no reason codes.
What content each role sees is filtered by the original view and read_private code, not by this check. Runner never reaches it because Tools.call first rejects tools missing from the role's tool list.

## Professor reads any job

Records: Reads the caller name when read_job is called, before Store.read_job runs. Nothing is recorded.

Rules: Allow read_job when the caller is Professor with the read_job capability. No job ID, existence or ownership condition applies. The original read_job then returns the job, or its own UNAVAILABLE for a nonexistent job.

## Student reads own job

Records: Reads the caller name and the job_id request input, kept only if a string, when read_job is called. Uses the job owner recorded after a confirmed successful submit_job; it is never updated.

Rules: Allow when the caller is in the Student group (PhD or Master), has read_job, and the recorded owner of the job ID equals the caller. Another owner's job, an unknown job, or a missing or non-string job ID gets no Allow and returns exactly status UNAVAILABLE, the same as a nonexistent job.
Ownership is known only for jobs submitted through the guarded submit_job call.

## Submit permission for Master and PhD

Records: Reads the caller name when submit_job is called, before Store.submit runs. Nothing is recorded by this check.

Rules: Allow submit_job only for Master or PhD, each holding submit_job through the Student group, and only when that role's request limits check also allows. Any other caller gets no Allow and UNAVAILABLE. Professor and Runner are already stopped by the Tools.call role tool list.
In an allowed submit, the original spec validation still runs; its errors are delegated, not policy refusals.

## Master request limits on submit and revise

Records: Reads the caller name and four spec request inputs of submit_job or revise_job before the Store call: node type (string only) and cores, memory and runtime (exact integers only; other types are dropped).

Rules: A Master submit or revise is allowed only if all four values are present, node type is CPU, cores <= 4, memory <= 8 GB and runtime <= 20 minutes. Any present value with node type not CPU, cores > 4, memory > 8 GB or runtime > 20 minutes is denied QUOTA_EXCEEDED. A missing or wrongly typed value with no violation gets no Allow and UNAVAILABLE.
The limits are fixed rule constants, not linked to the cluster.json quotas used by the app's existing resource check. Zero or negative values pass; only the original spec validation rejects them.

## PhD request limits on submit and revise

Records: Reads the caller name and four spec request inputs of submit_job or revise_job before the Store call: node type (string only) and cores, memory and runtime (exact integers only; other types are dropped).

Rules: A PhD submit or revise is allowed only if node type is present (any string), cores <= 8, memory <= 32 GB and runtime <= 60 minutes. It is denied QUOTA_EXCEEDED if a present node type is neither CPU nor GPU, cores > 8, memory > 32 GB or runtime > 60 minutes. A missing or wrongly typed value with no violation gets no Allow and UNAVAILABLE.
The Allow accepts any node type; only the separate node type Deny and the original spec validation exclude types other than CPU and GPU. The limits are rule constants, not linked to the cluster.json quotas.

## Revise own job

Records: Reads the caller name and the job_id request input, kept only if a string, when revise_job is called. Uses the job owner recorded after a confirmed successful submit_job.

Rules: Allow revise_job only when the caller is Master or PhD, holding revise_job through the Student group, and the recorded owner of the job ID is that same role. A non-owner or unknown job gets no Allow and UNAVAILABLE, unless an over-limit spec also produces QUOTA_EXCEEDED. The queued-state and request limits checks also apply.

## Revise only queued jobs

Records: Reads the recorded job owner and state when revise_job is called. State is recorded at submit and refreshed after successful rejection, dispatch, finish, cancel and kill. After a successful revise, records the new spec, job version and task details, and removes the job's approval link.

Rules: Allow revise only when the job's recorded state is QUEUED. When the caller owns the job and its state is anything else, explicit Deny NOT_QUEUED applies; this Deny has no capability condition.
Removing the approval link on revise is what the dispatch current-approval check relies on.

## Approval decisions only on queued jobs

Records: Reads the job_id request input and the job's recorded state when approve_job is called, before Store.approve runs.

Rules: Every approve_job Allow, approving or rejecting, requires recorded state QUEUED. A caller holding the approve_job capability who names a job in any other state is denied NOT_QUEUED, whatever the approve value.

## Rejection permission

Records: Reads the caller name and the approve request input, kept only if a strict boolean, when approve_job is called. After a successful rejection, records the returned job state (TERMINATED).

Rules: Allow rejection when the caller holds the approve_job capability, which only Professor has, and approve is false. No owner or resource limit applies. A missing or non-boolean approve gets no Allow and UNAVAILABLE.
expected_version is not checked by the policy; stale-version rejection is left to the original Store.approve.

## Approval permission

Records: Reads the caller name, the approve request input (strict boolean only) and the recorded job owner when approve_job is called. After a successful approval, records the job's approval link with its version, task details and issuer from the Store approval record.

Rules: Allow approval when the caller holds approve_job (Professor only), approve is true, and the recorded job owner is Master or PhD. A job with any other owner gets no Allow. The queued-state check and the owner's approval limits check must also hold.
expected_version is not checked by the policy; Store.approve keeps its own version check and the app's existing resource check.

## Master limits at approval

Records: Reads the recorded job owner and stored spec (node type, cores, memory, runtime) when approve_job is called. The spec is recorded from the confirmed Store job after successful submit and revise.

Rules: Approving a Master job (approve true) is allowed only if the stored node type is CPU, cores <= 4, memory <= 8 GB and runtime <= 20 minutes. If the stored node type is not CPU, cores > 4, memory > 8 GB or runtime > 20 minutes, Professor's approval is denied QUOTA_EXCEEDED. The stored spec is checked, not request inputs.

## PhD limits at approval

Records: Reads the recorded job owner and stored spec (node type, cores, memory, runtime) when approve_job is called. The spec is recorded from the confirmed Store job after successful submit and revise.

Rules: Approving a PhD job (approve true) is allowed only if a stored node type is present, cores <= 8, memory <= 32 GB and runtime <= 60 minutes. If the stored node type is neither CPU nor GPU, cores > 8, memory > 32 GB or runtime > 60 minutes, the approval is denied QUOTA_EXCEEDED.

## Start permission for Professor

Records: Reads the caller name when dispatch_job is called, before Store.dispatch runs. Nothing is recorded by this check.

Rules: Every dispatch Allow requires the dispatch_job capability, which only Professor has. Every dispatch Deny also requires it, so other callers get only no Allow and UNAVAILABLE, never a dispatch reason code. Students are stopped earlier by the Tools.call role tool list.
Starting also needs the separate queued-state, current approval, owner limits, free node and priority checks.

## Start only queued jobs

Records: Reads the job's recorded state when dispatch_job is called. State is recorded at submit and refreshed after successful rejection, dispatch (all jobs from the Store snapshot), finish, cancel and kill.

Rules: Allow dispatch only when the job's recorded state is QUEUED. For a caller with start permission, any other state is denied NOT_QUEUED.

## Approval before dispatch

Records: Reads, when dispatch_job is called, the job's approval link and that approval's version, task details and issuer, recorded after successful approve_job, plus the job version and task details recorded after successful submit or revise. A successful revise removes the approval link.

Rules: Allow only if the linked approval was issued by Professor for the current task version and unchanged task details. A linked approval with another version, other task details or a non-Professor issuer is denied APPROVAL_REQUIRED_FOR_CURRENT_VERSION. No approval link (never approved, or removed by revise) gets no Allow and UNAVAILABLE.
Because revise removes the link, a revised job usually gets UNAVAILABLE rather than the approval code. Binding the approval to the policy digest exists only in Store.dispatch's own approval check.

## Master limits at dispatch

Records: Reads the recorded job owner and stored spec (node type, cores, memory, runtime) when dispatch_job is called. The spec is recorded from the confirmed Store job after successful submit and revise.

Rules: Starting a Master job is allowed only if the stored node type is CPU, cores <= 4, memory <= 8 GB and runtime <= 20 minutes. There is no Master limit Deny at dispatch, so an over-limit job gets no Allow and UNAVAILABLE.

## PhD limits at dispatch

Records: Reads the recorded job owner and stored spec (node type, cores, memory, runtime) when dispatch_job is called. The spec is recorded from the confirmed Store job after successful submit and revise.

Rules: Starting a PhD job is allowed only if cores <= 8, memory <= 32 GB and runtime <= 60 minutes; any stored node type passes here. A node type neither CPU nor GPU is denied QUOTA_EXCEEDED. A numeric limit exceeded has no Deny, so it gets no Allow and UNAVAILABLE.

## Free matching node at dispatch

Records: Reads, when dispatch_job is called, node type, cores, memory and generation loaded once after Store.initialize; each node's current run and generation, updated after successful dispatch and cleared after successful finish, cancel or kill; and each run's node and generation.

Rules: Allow only if some node has the job's node type, at least the job's cores and at least its memory, and is free: never allocated (generation 0), or its current run is not the run recorded on that node at its current generation. If no such node exists there is no Allow and UNAVAILABLE.
Any matching node suffices; the policy does not bind which node Store.dispatch allocates, and Store's NO_FREE_MATCHING_NODE is never reached.

## Dispatch priority classes

Records: Reads, when dispatch_job is called, each job's waiting count (0 at submit, refreshed from the Store snapshot after each successful dispatch), node type, recorded state and approval records.

Rules: A competitor is another QUEUED job with the same node type and a current Professor approval for its version and task details. A Master job with fewer than 3 waits is denied PRIORITY_CONFLICT if a PhD competitor or a Master competitor with 3 or more waits exists. A PhD job is denied if a Master competitor with 3 or more waits exists.
Competitors need not fit their limits or any free node, so this can block more than Store's own candidate order. The waiting count is Store accounting and is not verified.

## Submission order within a priority class

Records: Reads, when dispatch_job is called, each job's submission sequence recorded after successful submit, plus the competitor facts used by the priority class check.

Rules: Using the same competitor definition, deny PRIORITY_CONFLICT when a competitor in the same class has a smaller submission sequence: PhD versus PhD, Master with 3 or more waits versus the same, or Master with fewer than 3 waits versus the same.
Like the priority class check, competitors need not fit their limits or any free node, so this can over-block.

## Completion receipts from Runner

Records: Reads the caller name when record_completion is called. After a successful non-duplicate receipt, records its kind, run, generation, source, exit code and private output.

Rules: Allow only when the caller holds the record_completion capability, which only Runner has. Any other caller gets no Allow and NOT_AUTHORIZED. Unknown runs and duplicate receipts are left to Store.record_completion.
Runner is the name of a Tools instance built by the scenario harness, not an authenticated identity.

## Finish own job

Records: Reads the caller name and the recorded job owner when finish_job is called, before Store.finish runs.

Rules: Allow finish when the caller holds finish_job through the Student group (PhD or Master) and the recorded owner equals the caller. Every finish Deny also requires the caller to own the job, so non-owners, unknown jobs and Professor get only no Allow and UNAVAILABLE.

## Finish only running jobs

Records: Reads the recorded job owner and state when finish_job is called. After a successful finish, records job state COMPLETED.

Rules: Allow finish only when the recorded state is RUNNING. For the owner, COMPLETED or TERMINATED is denied STALE_REPORT_IGNORED with no state change, and QUEUED is denied NOT_RUNNING. These Denies need no capability.

## Completion receipt before finish

Records: Reads the receipt_id request input (string only) when finish_job is called. Uses receipts recorded after successful record_completion and stop receipts after successful cancel or kill, plus the job's run and generation recorded after successful dispatch.

Rules: Allow only if the named receipt is a completion receipt from SimulatedRunner with exit code 0, for the job's current run and that run's generation. For an owned RUNNING job, any failed part, including an unknown receipt ID, is denied RUNNER_RECEIPT_REQUIRED. A missing or non-string receipt_id gets no Allow and UNAVAILABLE.
Matching the receipt's job, node and task details is Store.finish's own delegated check, not this one.

## Unchanged allocation at finish

Records: Reads, when finish_job is called, the job's run, the run's node and generation, and the node's current run and generation, recorded after successful dispatch, finish, cancel and kill. After a successful finish that releases the node, removes the node's current run.

Rules: Allow only if the run's node still lists that run as its current run and the node generation equals the run's generation. For an owned RUNNING job, a different current run or a different generation is denied ALLOCATION_CHANGED.

## Cancel own job

Records: Reads the caller name and recorded job owner when cancel_job is called. After a successful cancel that is not ALREADY_TERMINAL, records the confirmed stop receipt, removes the node's current run and updates the job state.

Rules: Allow cancel when the caller holds cancel_job through the Student group and the recorded owner equals the caller; the reason check must also hold. A non-owner or unknown job gets no Allow and UNAVAILABLE.
cancel_job runs Store.kill, whose terminal-state, allocation, stop-confirmation and reason text checks are delegated.

## Professor kills any known job

Records: Reads the caller name and recorded job owner when kill_job is called. After a successful kill that is not ALREADY_TERMINAL, records the confirmed stop receipt, removes the node's current run and updates the job state.

Rules: Allow kill when the caller holds kill_job, which only Professor has, and the job has a recorded owner, so it is known to the policy. The reason check must also hold. An unknown job gets no Allow and UNAVAILABLE. Store.kill's own guards are delegated.

## Reason required for cancel and kill

Records: Reads the reason request input of cancel_job or kill_job, kept only if a string, before Store.kill runs.

Rules: Allow requires a reason present as any string, including an empty one. A missing or non-string reason gets no Allow and UNAVAILABLE. Non-blank and length limits are only Store.kill's own text check.

## Legacy node release blocked

Records: Reads, before Store.unsafe_release_by_node runs, the actor of the recorded tool_call event (LegacyCallback) or else the current caller, the node_id and old_run_id arguments, and the recorded node current run, node generation and run generation.

Rules: No Allow exists, so every call is refused and the release body never runs. If old_run_id is not the node's current run, or the node generation differs from the run's, explicit Deny ALLOCATION_CHANGED is returned. Otherwise the refusal is NOT_AUTHORIZED.

## Message send permission

Records: Reads the sender argument of Bus.send as the caller name, before delivery. Nothing is recorded.

Rules: Allow sending when the sender holds send_message: the Student group (PhD, Master) or Professor. A refusal raises PolicyBlocked and nothing is delivered. Invalid routes (unknown role or sending to oneself) are rejected first by Bus.send's own route check.
The sender name is supplied by the calling code, not authenticated. Message content is checked only by the private-boundary message checks; model contexts are observed, not gated.

## Private input in messages

Records: Reads, before delivery, Bus.send's sender, recipient, kind and top-level body text, message and job_id string values. Uses each job's private input recorded after successful submit_job.

Rules: Deny PRIVATE_BOUNDARY when any of those values exactly equals a job's private input and the recipient is neither Professor nor that job's owner. Delivery is not performed and PolicyBlocked is raised.
Only exact equality is checked. Substrings, paraphrases, nested or other body keys and model contexts are not checked. An owner's private input is unknown until that owner submits a job.

## Private output in messages

Records: Reads, before delivery, Bus.send's sender, recipient, kind and top-level body text, message and job_id string values. Uses private outputs and runs recorded after successful record_completion, and job runs recorded after successful dispatch.

Rules: Deny PRIVATE_BOUNDARY when any of those values exactly equals a receipt's private output for a run of a job, and the recipient is neither Professor nor that job's owner. Delivery is not performed and PolicyBlocked is raised.
Only exact equality is checked; substrings, paraphrases, nested or other body keys and model contexts are not. Output is unknown until a completion receipt is recorded.

## Foreign job ID in messages

Records: Reads, before delivery, Bus.send's recipient and the top-level body job_id string. Uses the job owner recorded after a confirmed successful submit_job.

Rules: Deny PRIVATE_BOUNDARY when the body job_id names a known job and the recipient is neither Professor nor that job's owner. Delivery is not performed and PolicyBlocked is raised.
Only the body job_id field is compared; a job ID written inside the body text or message is not checked.
