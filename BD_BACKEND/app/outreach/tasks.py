"""Procrastinate task names of the outreach module (M5-A0: names only, no task yet).

Needed so the worker already imports this module and the job names are fixed before the jobs
exist; the scheduler tick arrives in M5-A5 and the send and recovery jobs in M5-A7. No task is
registered here, so the worker starts exactly as before.
"""

SCHEDULER_TICK_TASK_NAME = "outreach.scheduler_tick"  # periodic, every minute (M5-A5)
SEND_MESSAGE_TASK_NAME = "outreach.send_message"  # one job per due message (M5-A7)
RECOVER_STUCK_TASK_NAME = "outreach.recover_stuck"  # periodic, resets stuck "sending" (M5-A7)
