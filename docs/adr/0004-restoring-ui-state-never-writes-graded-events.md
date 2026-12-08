# Restoring the call screen never writes graded events

Some reads are logged because grading depends on them: opening a document (the Pre-Enrollment Checklist, a Summary of Benefits) and every search or lookup append events that checks read. When the call screen reloads, it restores what it can from unlogged reads (session, transcript, record, applications) and asks the learner to repeat a logged action, such as reopening the checklist, rather than replaying it on their behalf. Replaying would put events in the log the learner didn't cause and could turn a failed check into a pass.
