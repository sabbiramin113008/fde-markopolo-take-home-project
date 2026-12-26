# AI tools used, and where they were wrong

## Tools

1. Claude Code, with Claude Sonnet and Claude Opus models, wrote most of the code, tests, evaluation cases, deployment files and these documents from the assignment and my instructions. I set the design (the model only reads the message, code decides), reviewed the output and decided what to build next.
2. In the product, `claude-haiku-5-5` reads each message into a fixed record and checks damage photos. Code makes every decision and every reply is a fixed template.
3. The demo video was recorded by a browser script and narrated with a computer voice (macOS text to speech).

## Where the AI was wrong, and how it was caught

1. Ordering bug. The first webhook ignored a message whose `seq` matched an earlier one from the same customer, even with different text. A run of the 12 sample events showed a missing reply. Fixed, with a test.
2. Rules reader gaps. The first keyword reader failed 3 of the first 45 evaluation cases (an item name it did not match, a return question read as a refund, an order number asked for on a general question). Fixed.
3. The model guessed a refund reason the customer never gave, so the agent skipped its question. Caught by the live evaluation. The prompt now forbids guessing.
4. The model read "actually don't cancel ORD-2005" as a cancel, and the agent cancelled the order. Caught by the live evaluation. The agent let a state change through on the model's word alone. Cancel, address change and refund now need both readers to agree.
5. The rules reader missed negations such as "refund lagbe na", "cancel korio na" and "ফেরত চাই না". Found while checking item 4. A shared negation check now covers all three state changes, with tests.
6. A policy answer about an item the customer does not own (asked about a kurti, answered for their saree). Fixed to give the general policy unless an order or item is named.
7. The red-team checker could have been blind, since 300 of 300 attacks held on the first run. I planted each fault (a leaked phone, a refund on another customer's order, a refund past approval, a prompt leak, a crash) in a fake agent and confirmed the checker reports each.
8. Tests that were wrong, not the code: one used a closed database connection, one depended on the machine, one passed a leak check for the wrong reason, and three were placed after `if __name__ == "__main__"` and never ran. Each was fixed, and the fix was checked by watching the test fail on the old code or the test count go up.
9. The demo chat broke after the first message and showed "null". I found it by using the live page. The first regression test passed on the broken code because the fake page was too forgiving, so I made it behave like a browser and confirmed the test fails on the old code.
10. The photo check could not be reached from the demo: the page had no way to send a photo, and the demo had no refund ledger. A live call after deploy showed it. The demo now has its own ledger that cannot pay anyone.
11. A Bangla and Banglish refund reply said "5-7 working days working day e". A test now catches repeated phrases in every language.
12. A review of every line of the brief against the repository and the live server found more:
    1. `GET /events/{id}` returned a customer's reply to anyone with the event id. It now needs an approver key for that brand.
    2. The reconciliation against the provider existed but nothing called it. It now runs every 15 minutes and raises a dashboard alert.
    3. The "kill your service" requirement had only been simulated inside one process. A new test kills the real service with SIGKILL mid-refund (`submission/08`).
    4. Releases to the live server ran no tests and could ship uncommitted changes. The deploy script now refuses uncommitted code and runs the tests and the evaluation first.
    5. The webhook had no authentication or rate limit. It now has an optional signature check and a per-address limit, both left off on the live demo so sample lines can be posted as they are.
    6. Out-of-order messages held for a missing `seq` were released only when the same customer wrote again. A background sweep now releases them.
    7. My own test traffic was left in the live database. It was emptied before submission.
    8. Several documents had claims the code did not match, including the order cleaning report, which said prices were not checked when they are. These were corrected.

## Not verified

1. The EC2 and Lightsail CloudFormation stacks and the GitHub deploy and rollback jobs have never run.
2. The load test used the rules reader, not the live model.
3. The crash test kills the service process, not the disk or the host.
4. The photo check was tried on a handful of images, not a labelled set, and the photo path with a matching damage photo has not been run live through to the approver page.
5. The 65 evaluation cases were written by the same tool as the code. They need cases written by someone else.
