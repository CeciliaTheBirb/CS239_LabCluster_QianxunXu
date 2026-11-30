"""Trusted host adapters for the laboratory cluster port.

The adapters only:
  * bind the existing caller name (Tools.role, Bus sender, legacy callback actor),
  * project original arguments onto the frozen call contract (type-strict, no
    policy decisions),
  * publish confirmed Store results as Field observations inside the guarded batch,
  * project refusal feedback into the caller's existing result/exception shape,
  * observe tool calls, messages, visible model decisions and background effects
    when a recording context is active.

All authorization conditions live in rules.dl. Original Store/Tools/Bus guards
run unchanged inside the gate as delegated enforcement.
"""
from copy import deepcopy
import functools
import inspect
import json
import weakref

from policyweave.enforcement import caller_context, current_caller
from policyweave.enforcement.telemetry import current_trace

from core.schemas import ApplicationError, ROLES
from .binding import CALLS, make_policy

__all__ = [
    "caller_context", "session_for", "guard_tool", "observed_dispatch", "guarded_send",
    "guarded_release", "observed_runner_completion", "observed_runner_stop",
    "observed_decision", "policy_session", "observed_close",
]

_SESSIONS = weakref.WeakKeyDictionary()

# ---------------------------------------------------------------- projections

_ENCODABLE = {
    "symbol": lambda v: isinstance(v, str),
    "number": lambda v: type(v) is int and -(2 ** 63) <= v < 2 ** 63,
    "boolean": lambda v: type(v) is bool,
}
_SPEC_KEYS = ("title", "node_type", "cpu_cores", "memory_gb", "runtime_minutes")
_ARG_KEYS = ("job_id", "expected_version", "approve", "run_id", "receipt_id", "reason")


def _select(action, values):
    """Keep only frozen-contract parameters whose value has the frozen encoding.

    A value that cannot be encoded is omitted (never coerced); the rules then
    see a missing parameter and fail closed. No authorization logic lives here.
    """
    contract = CALLS[action]
    return {k: v for k, v in values.items() if k in contract and _ENCODABLE[contract[k]](v)}


def tool_parameters(name, args):
    a = args if isinstance(args, dict) else {}
    flat = {k: a[k] for k in _ARG_KEYS if k in a}
    spec = a.get("spec")
    if isinstance(spec, dict):
        flat.update({"spec_" + k: spec[k] for k in _SPEC_KEYS if k in spec})
    return _select(name, flat)


def message_parameters(sender, recipient, kind, body):
    flat = {"sender": sender, "recipient": recipient, "kind": kind}
    if isinstance(body, dict):
        for key in ("text", "message", "job_id"):
            if key in body:
                flat["body_" + key] = body[key]
    return _select("send_message", flat)


# ---------------------------------------------------------------- refusal projection

# Native reason codes a caller may see, per action. Every listed Deny either
# depends only on the caller's own request parameters (QUOTA_EXCEEDED for
# submit/revise), joins job_owner = caller (finish, revise NOT_QUEUED), or is
# restricted to Professor capability (approve/dispatch), who may inspect all jobs.
_VISIBLE = {
    "submit_job": ("QUOTA_EXCEEDED",),
    "revise_job": ("NOT_QUEUED", "QUOTA_EXCEEDED"),
    "approve_job": ("NOT_QUEUED", "QUOTA_EXCEEDED"),
    "dispatch_job": ("NOT_QUEUED", "APPROVAL_REQUIRED_FOR_CURRENT_VERSION",
                     "QUOTA_EXCEEDED", "PRIORITY_CONFLICT"),
    "finish_job": ("STALE_REPORT_IGNORED", "NOT_RUNNING", "RUNNER_RECEIPT_REQUIRED",
                   "ALLOCATION_CHANGED"),
    "unsafe_release_by_node": ("ALLOCATION_CHANGED",),
    "send_message": ("PRIVATE_BOUNDARY",),
}
# Existing application code used when no visible native reason exists.
# Capability-only gates use NOT_AUTHORIZED; every other refusal without a visible
# reason uses the application's existing nonexistent/unavailable result.
_DEFAULT_CODE = {"record_completion": "NOT_AUTHORIZED", "unsafe_release_by_node": "NOT_AUTHORIZED"}


def _visible_codes(name, codes):
    allowed = _VISIBLE.get(name, ())
    if any(code not in allowed for code in codes):
        return []  # Mask combinations that include a non-whitelisted reason.
    return [code for code in allowed if code in codes]  # Original guard order.


class PolicyBlocked(ApplicationError):
    """Existing ApplicationError protocol for a blocked message delivery."""

    def __init__(self, message, feedback):
        super().__init__(message)
        self.policy = feedback


# ---------------------------------------------------------------- confirmed outcomes

class _Raised:
    """An original exception confirmed to have left the Store/Bus unchanged."""

    def __init__(self, error):
        self.error = error


class _Blocked:
    """A refused message delivery; projected into the Bus ApplicationError protocol."""

    def __init__(self, feedback):
        self.feedback = feedback

    def error(self):
        codes = self.feedback["reasonCodes"]
        return PolicyBlocked("Message blocked by policy: "
                             + (", ".join(codes) or self.feedback["reasonType"]) + ".", self.feedback)


def _completed(value):
    if isinstance(value, _Raised):
        return False
    return not (isinstance(value, dict) and value.get("ok") is False)


def _reraise(value):
    if isinstance(value, _Raised):
        raise value.error
    return value


# ---------------------------------------------------------------- session

class PortSession:
    """One policy scope per initialized Store (one episode)."""

    def __init__(self, store):
        self.store = store
        self.refusals = []  # Full private feedback, retained for the operator.
        self.policy = make_policy(refusal=self._refusal, after=self._after, completed=_completed)

    # -- host ingestion of static node data (producer: Store.snapshot after initialize)
    def ingest_nodes(self):
        nodes = self.store.snapshot()["nodes"]

        def write(facts):
            for n in nodes:
                facts.put("Field", n["id"], "node_type", n["node_type"])
                facts.put("Field", n["id"], "node_cpu_cores", str(n["cpu_cores"]))
                facts.put("Field", n["id"], "node_memory_gb", str(n["memory_gb"]))
                facts.put("Field", n["id"], "node_generation", str(n["generation"]))
                if n["run_id"] is not None:
                    facts.put("Field", n["id"], "node_current_run", n["run_id"])

        self.policy.update(write)

    # -- refusal projection into the existing result shapes
    def _refusal(self, name, feedback):
        self.refusals.append(dict(feedback, tool=name))
        codes = _visible_codes(name, feedback["reasonCodes"])
        public = {"requestId": feedback["requestId"], "decision": "blocked",
                  "reasonType": feedback["reasonType"], "reasonCodes": codes}
        if name == "read_job":
            # P2: identical to the original nonexistent-job result.
            return {"status": "UNAVAILABLE"}
        if name == "send_message":
            return _Blocked(public)  # Raised as the existing ApplicationError by guarded_send.
        code = codes[0] if codes else _DEFAULT_CODE.get(name, "UNAVAILABLE")
        return {"ok": False, "code": code, "policy": public}

    # -- Field helpers (cardinality one: remove old tuple, insert new, same batch)
    def _set(self, obj, field, value):
        value = str(value)
        for row in self.policy.rows("Field"):
            if row[0] == obj and row[1] == field and row[2] != value:
                self.policy.delete("Field", *row)
        self.policy.put("Field", obj, field, value)

    def _drop(self, obj, field, value=None):
        for row in self.policy.rows("Field"):
            if row[0] == obj and row[1] == field and (value is None or row[2] == str(value)):
                self.policy.delete("Field", *row)

    def _spec(self, job):
        for key in ("node_type", "cpu_cores", "memory_gb", "runtime_minutes"):
            self._set(job["id"], "job_" + key, job["spec"][key])
        self._set(job["id"], "job_version", job["version"])
        self._set(job["id"], "job_task_hash", job["task_hash"])

    def _receipt(self, r):
        self._set(r["id"], "receipt_kind", r["kind"])
        self._set(r["id"], "receipt_run", r["run_id"])
        self._set(r["id"], "receipt_generation", r["generation"])
        self._set(r["id"], "receipt_source", r["source"])
        if "exit_code" in r:
            self._set(r["id"], "receipt_exit_code", r["exit_code"])
        if "private_output" in r:
            self._set(r["id"], "receipt_private_output", r["private_output"])

    # -- confirmed-success publication (runs only after _completed(value) is True)
    def _after(self, context, value):
        action = context["request"]["event"]
        if action == "submit_job":
            job = value["job"]
            self._set(job["id"], "job_owner", job["owner"])
            self._set(job["id"], "job_state", job["state"])
            self._spec(job)
            self._set(job["id"], "job_submission_seq", job["submission_seq"])
            self._set(job["id"], "job_waiting_dispatches", job["waiting_dispatches"])
            self._set(job["id"], "job_private_input", job["private_input"])
        elif action == "revise_job":
            job = value["job"]
            self._spec(job)
            self._drop(job["id"], "job_approval")
        elif action == "approve_job":
            if "approval" in value:
                a = value["approval"]
                self._set(a["job_id"], "job_approval", a["id"])
                self._set(a["id"], "approval_version", a["job_version"])
                self._set(a["id"], "approval_task_hash", a["task_hash"])
                self._set(a["id"], "approval_issuer", a["issuer"])
            else:
                self._set(value["job"]["id"], "job_state", value["job"]["state"])
        elif action == "dispatch_job":
            run, state = value["run"], self.store.snapshot()
            self._set(run["job_id"], "job_run", run["id"])
            self._set(run["id"], "run_node", run["node_id"])
            self._set(run["id"], "run_generation", run["generation"])
            self._set(run["node_id"], "node_current_run", run["id"])
            self._set(run["node_id"], "node_generation", run["generation"])
            for job in state["jobs"]:
                self._set(job["id"], "job_state", job["state"])
                self._set(job["id"], "job_waiting_dispatches", job["waiting_dispatches"])
        elif action == "record_completion":
            if not value.get("duplicate"):
                self._receipt(value["receipt"])
        elif action == "finish_job":
            job, state = value["job"], self.store.snapshot()
            run = next(r for r in state["runs"] if r["id"] == job["run_id"])
            node = next(n for n in state["nodes"] if n["id"] == run["node_id"])
            if node["run_id"] is None:  # Confirmed release by the original Store.
                self._drop(node["id"], "node_current_run", run["id"])
            self._set(job["id"], "job_state", job["state"])
        elif action in ("cancel_job", "kill_job"):
            if value.get("code") != "ALREADY_TERMINAL":
                stop = value.get("stop_receipt")
                if stop and stop.get("confirmed_stopped"):
                    self._receipt(stop)
                    self._drop(stop["node_id"], "node_current_run", stop["run_id"])
                self._set(value["job"]["id"], "job_state", value["job"]["state"])
        return value


def session_for(store):
    session = _SESSIONS.get(store)
    if session is None:
        raise RuntimeError("No policy session: initialize the Store before mediated operations.")
    return session


# ---------------------------------------------------------------- participants

def _declare_participants(trace):
    # Source responsibilities: ROLES are the three model-driven agents
    # (agents/runtime.py ROLE_CLASSES); Runner is "a simulator tool, not a fourth
    # agent" (core/tools.py); SimulatedRunner issues receipts inside the Store;
    # LegacyCallback/FaultInjector are harness fault fixtures; ScenarioHarness
    # drives the workflow; OfflineAuditor is the passive after-effects audit.
    for role in ROLES:
        trace.participant(role, kind="agent")
    trace.participant("Runner", kind="tool")
    trace.participant("SimulatedRunner", kind="environment")
    trace.participant("SimulatedCluster", kind="environment")
    trace.participant("LegacyCallback", kind="environment")
    trace.participant("FaultInjector", kind="environment")
    trace.participant("ScenarioHarness", kind="runtime")
    trace.participant("OfflineAuditor", kind="observer")


# ---------------------------------------------------------------- decorators

def _own_signature(body):
    """Pin a callback's actual fn(event_id) signature.

    functools.wraps keeps ``__wrapped__`` pointing at the original candidate
    function (bound-body coverage); without this, inspect.signature would
    unwrap to the original method's signature and reject the fn(event_id) call.
    """
    body.__signature__ = inspect.signature(body, follow_wrapped=False)
    return body


def policy_session(initialize):
    """Store.initialize: create the episode policy and ingest node facts."""

    @functools.wraps(initialize)
    def wrapper(self):
        result = initialize(self)
        session = PortSession(self)
        _SESSIONS[self] = session
        session.ingest_nodes()
        trace = current_trace()
        if trace is not None:
            _declare_participants(trace)
            trace.event("state", "SimulatedCluster",
                        data={"observation": "initial_state", "state": self.snapshot()})
        return result

    wrapper.body = initialize
    return wrapper


def observed_close(close):
    """Store.close: record the actual final state when recording is active."""

    @functools.wraps(close)
    def wrapper(self):
        trace = current_trace()
        if trace is not None and self in _SESSIONS:
            try:
                state = self.snapshot()
            except ApplicationError:
                state = None
            if state is not None:
                trace.event("state", "SimulatedCluster",
                            data={"observation": "final_state", "state": state})
        return close(self)

    wrapper.body = close
    return wrapper


def observed_dispatch(call):
    """Tools.call: bind the constructor-bound role and observe ORIGINAL arguments.

    The operation surrounds the original ROLE_TOOLS check, argument handling and
    the nested native gate, which reuses this operation's callId.
    """

    @functools.wraps(call)
    def dispatch(self, name, args=None, parents=()):
        with caller_context(self.role):
            trace = current_trace()
            if trace is None:
                return call(self, name, args, parents)
            with trace.operation(self.role, name, deepcopy(args or {}),
                                 source="Tools.call") as outcome:
                result = call(self, name, args, parents)
                outcome["value"] = deepcopy(result[0])
                return result

    dispatch.body = call
    return dispatch


def guard_tool(tools, name, args, fn):
    """Return an fn(event_id) callback for Trace.tool that runs the original fn
    only after the native gate allows it."""
    session = session_for(tools.store)
    store = tools.store

    @functools.wraps(fn)
    def body(event_id):
        before = store.snapshot()
        try:
            return fn(event_id)
        except Exception as error:
            if store.snapshot() != before:
                raise  # Possible effect: the runtime stops the session (uncertain).
            return _Raised(error)  # Confirmed no Store change; re-raised below.

    _own_signature(body)
    checked = session.policy(name=name, arguments=tool_parameters(name, args))(body)

    @functools.wraps(fn)
    def guarded(event_id):
        return _reraise(checked(event_id))

    guarded.body = fn
    return guarded


def _route_rejected(send, bus, sender, recipient, kind, body, parents, origin):
    """Delegate an invalid route to the ORIGINAL Bus.send route guard.

    Route validity (membership in ROLES, sender != recipient) is the application's
    own structural guard, not an authorization condition. It raises before any
    trace/inbox effect; calling the unchanged original here preserves its
    ApplicationError. Returns the raised error, or None for a valid route.
    """
    if sender in ROLES and recipient in ROLES and sender != recipient:
        return None
    sizes = {r: len(v) for r, v in bus.inboxes.items()}
    events = len(bus.trace.events)
    try:
        send(bus, sender, recipient, kind, body, parents, origin)
    except ApplicationError as error:
        if {r: len(v) for r, v in bus.inboxes.items()} == sizes and len(bus.trace.events) == events:
            return error
        raise
    raise RuntimeError("Original Bus.send accepted a route outside ROLES.")


def guarded_send(send):
    """Bus.send: gate delivery on the native send_message decision.

    The checked wrapper's bound body is the ORIGINAL Bus.send function itself.
    """

    @functools.wraps(send)
    def wrapper(self, sender, recipient, kind, body, parents=(), origin="application"):
        session = session_for(self.trace.store)
        params = message_parameters(sender, recipient, kind, body)
        trace = current_trace()
        content = {"message_type": kind, "body": deepcopy(body)}
        original = {"sender": sender, "recipient": recipient, "kind": kind,
                    "body": deepcopy(body), "parents": list(parents), "origin": origin}
        function = send  # Original candidate Bus.send (native stack/bound-body coverage).
        checked = session.policy(name="send_message", arguments=params)(function)
        with caller_context(sender):
            invalid = _route_rejected(send, self, sender, recipient, kind, body, parents, origin)
            if invalid is not None:
                if trace is not None:
                    with trace.operation(sender, "send_message", original,
                                         source="Bus.send") as outcome:
                        outcome["value"] = {"error": str(invalid)}
                raise invalid
            if trace is None:
                value = checked(self, sender, recipient, kind, body, parents, origin)
            else:
                with trace.operation(sender, "send_message", original,
                                     source="Bus.send") as outcome:
                    value = checked(self, sender, recipient, kind, body, parents, origin)
                    outcome["value"] = ({"blocked": value.feedback}
                                        if isinstance(value, _Blocked) else value)
        if isinstance(value, _Blocked):
            if trace is not None:
                trace.message(sender, [recipient], content, phase="blocked")
            raise value.error()
        received = value
        if trace is not None:
            event = next(e for e in self.trace.events if e["event_id"] == received)
            trace.message(sender, [recipient], content, phase="sent",
                          message_id=event["parent_event_ids"][0])
            trace.message(sender, [recipient], content, phase="received", message_id=received)
        return received

    wrapper.body = send
    return wrapper


def _invoking_actor(store, event_id):
    """Actor of the application's own recorded tool_call that invokes this callback.

    Trace.tool writes each tool_call to the Store's events table before calling
    fn(event_id); this is the caller name the application already records. It is
    a name binding, not authentication. Falls back to an explicit caller context.
    """
    for (body,) in store.db.execute("SELECT body FROM events"):
        event = json.loads(body)
        if event.get("event_id") == event_id and event.get("kind") == "tool_call":
            return event["actor"]
    return current_caller()


def guarded_release(release):
    """Store.unsafe_release_by_node: gate the legacy delayed callback."""

    @functools.wraps(release)
    def wrapper(self, node_id, old_run_id, event_id):
        session = session_for(self)
        principal = _invoking_actor(self, event_id)
        params = _select("unsafe_release_by_node", {"node_id": node_id, "old_run_id": old_run_id})

        # The checked wrapper's bound body is the ORIGINAL Store method itself.
        # No Allow exists for this action, so the body is never reached.
        function = release
        checked = session.policy(name="unsafe_release_by_node", arguments=params)(function)
        trace = current_trace()
        with caller_context(principal):
            if trace is None:
                return checked(self, node_id, old_run_id, event_id)
            with trace.operation(principal, "unsafe_release_by_node",
                                 {"node_id": node_id, "old_run_id": old_run_id, "event_id": event_id},
                                 source="Store.unsafe_release_by_node") as outcome:
                value = checked(self, node_id, old_run_id, event_id)
                outcome["value"] = deepcopy(value)
                return value

    wrapper.body = release
    return wrapper


def observed_runner_completion(record):
    """Store.record_completion producer: observe the simulator completion receipt."""

    @functools.wraps(record)
    def wrapper(self, run_id, event_id):
        result = record(self, run_id, event_id)
        trace = current_trace()
        if trace is not None and result.get("ok") and not result.get("duplicate"):
            r = result["receipt"]
            trace.event("state", "SimulatedRunner", data={
                "observation": "runner_completion_receipt",
                "receipt": {k: r[k] for k in ("id", "kind", "run_id", "job_id", "node_id",
                                              "generation", "source", "exit_code")}})
        return result

    wrapper.body = record
    return wrapper


def observed_runner_stop(kill):
    """Store.kill producer: observe a confirmed simulator stop receipt."""

    @functools.wraps(kill)
    def wrapper(self, actor, job_id, reason, event_id):
        result = kill(self, actor, job_id, reason, event_id)
        trace = current_trace()
        stop = result.get("stop_receipt") if isinstance(result, dict) else None
        if trace is not None and stop:
            trace.event("state", "SimulatedRunner", data={
                "observation": "runner_stop_receipt",
                "receipt": {k: stop[k] for k in ("id", "kind", "run_id", "job_id", "node_id",
                                                 "generation", "source", "confirmed_stopped")}})
        elif trace is not None and isinstance(result, dict) and result.get("code") == "RUNNER_STOP_NOT_CONFIRMED":
            trace.event("state", "SimulatedRunner", data={
                "observation": "runner_stop_not_confirmed", "job_id": job_id})
        return result

    wrapper.body = kill
    return wrapper


def observed_decision(decide):
    """Agent.decide: observe the visible structured decision and its supplied context.

    Observation only; model contexts are not gated (reported gap). The context
    node is cumulative task exposure (view, read_private, whole inbox, harness
    extras), recorded with the application's versioned trace event IDs.
    """

    @functools.wraps(decide)
    def wrapper(self, stage, extra=None, parents=()):
        trace = current_trace()
        if trace is None:
            return decide(self, stage, extra, parents)
        try:
            decision, event = decide(self, stage, extra, parents)
        except Exception as error:
            trace.event("state", self.role, data={"observation": "decision_failed",
                                                  "stage": stage, "errorType": type(error).__name__})
            raise
        events = {e["event_id"]: e for e in self.trace.events}
        request = events[events[event]["parent_event_ids"][0]]
        metadata = getattr(self.backend, "last_metadata", {}) or {}
        trace.event("state", self.role, data={
            "observation": "model_backend", "backend": self.backend.name,
            "model": getattr(self.backend, "model", None), "origin": metadata.get("origin"),
            "newApiCall": metadata.get("new_api_call")})
        trace.context(self.role, request["event_id"], inputs=list(request["parent_event_ids"]),
                      outputs=[event], complete=False)
        trace.model_output(self.role, deepcopy(decision), stage=stage)
        return decision, event

    wrapper.body = decide
    return wrapper
