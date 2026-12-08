# Medicare Sales Call Simulator

A practice ground for Medicare Advantage sales calls: a learner talks to an AI customer, researches
fictional plans, keeps a customer record, and gets a debrief graded from what they said and did.

## The call

**Session**:
One learner's attempt at one scenario, from creation through the debrief.
_Avoid_: attempt, run

**Call**:
The live part of a session, between call start and call end.
_Avoid_: conversation, meeting

**Channel**:
How the call is held: text (typed turns) or voice (spoken over a live audio room). Fixed when the session is created.
_Avoid_: mode

**Learner**:
The person practicing, in the role of the licensed agent.
_Avoid_: user, agent (when the person is meant), rep

**Customer**:
The AI-played beneficiary the learner is talking to.
_Avoid_: caller, beneficiary (in code), persona

**Utterance**:
One line spoken or typed by the learner or the customer during the call.
_Avoid_: message, line (in code), transcript entry

**Turn**:
In a text call, one learner utterance and the customer reply it gets.
_Avoid_: exchange, round

**Dropped reply**:
A turn whose learner utterance was saved but whose customer reply never came, because of hold, call end or a failed model call.
_Avoid_: lost turn

**Delivered**:
An utterance the other side actually heard. Speech cut off before it played back isn't delivered and doesn't count as said.
_Avoid_: sent, spoken

**Hold**:
A pause the learner puts the call on. The customer stops talking and nothing they say is generated while it lasts.
_Avoid_: mute, pause

**Rejoin**:
Coming back to a call that is still live after the call screen reloaded or the audio dropped.
_Avoid_: reconnect (that's the voice model's own session restarting), resume

**Spoken order**:
The order utterances were actually said in. In a voice call it can differ from the order they were saved in.
_Avoid_: transcript order, arrival order (when spoken order is meant)

## Truth and the log

**Scenario truth**:
The facts of a case that the learner must discover: the customer's real doctors, drugs, coverage, and the acceptable outcomes.
_Avoid_: ground truth, answer

**Event log**:
The append-only record of everything that happened in a session: utterances, searches, lookups, saves, application steps.
_Avoid_: history, audit trail

**Pinned content**:
The scenario, catalog, rule set and rubric versions a session was created against. A session is always graded against its pinned content.
_Avoid_: snapshot, content version (alone)

## Research

**Search**:
A research action that returns candidates (plans, providers, drugs, pharmacies) without verifying anything.
_Avoid_: query, lookup (when nothing is verified)

**Lookup**:
A research action that verifies one fact about a plan: a provider location's network status, a drug's formulary entry, a pharmacy's network status, or a side-by-side compare of those.
_Avoid_: check (that's grading), search

**Evidence pin**:
A lookup or utterance the learner attaches to the customer record as the basis for what they wrote. It keeps the result as the learner saw it.
_Avoid_: bookmark, citation

## Record and application

**Customer record**:
What the learner wrote down during the call: contact, doctors, drugs, pharmacy, coverage, notes, disposition.
_Avoid_: CRM, profile, notes (for the whole record)

**Application**:
An enrollment the learner starts for the customer. Draft, then submitted or withdrawn.
_Avoid_: enrollment (for the object), order

**Pre-Enrollment Checklist (PECL)**:
The plan document the learner must review with the customer, item by item, before submitting an application.
_Avoid_: checklist (alone, when another checklist could be meant)

**Consent**:
The customer's own delivered utterance agreeing to enroll, cited on the application.
_Avoid_: approval, signature

## Grading

**Ended call**:
A session after call end, as the evaluator sees it: its pinned content, its event log, its utterances in spoken order and its check results. It never changes.
_Avoid_: finished session, call record

**Check**:
A deterministic rule run over an ended call that produces a finding.
_Avoid_: test, validation, rule (alone)

**Finding**:
A check's result: a status plus the event sequence numbers or utterance ids it relied on.
_Avoid_: issue, violation

**Judge**:
The AI grader that reads the transcript and returns a status and quoted evidence for each judged rubric item.
_Avoid_: grader (alone), evaluator, LLM

**Rubric item**:
One graded criterion. Deterministic, judged or hybrid.
_Avoid_: criterion (in prose), question

**Debrief**:
The graded result of a session: every rubric item with its status and evidence, the score and a targeted retry.
_Avoid_: report, scorecard

**Answer key**:
The scenario truth and planted defects, shown only after the call ends.
_Avoid_: solution
