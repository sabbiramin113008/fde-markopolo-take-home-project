# AI tools used, and where they were wrong

**Draft for the author to confirm and edit before sending. It is written from the build log.**

## Tools

1. Claude Code (Claude Sonnet 5.5) wrote most of the code, tests, evaluation cases, deployment files and these documents, working from the assignment and my instructions. I set the design (deterministic core, model only reads the message), reviewed the output, and decided what to build next.
2. In the product, the language model reads each message into a fixed record. Code makes every decision, and every reply is a fixed template. The default reading model is `claude-haiku-5-5`, chosen for the cost limit. It has been run with a live key: 57 of 57 evaluation cases pass and the measured cost is about USD 0.00013 a message.

## Where the AI was wrong, and how it was caught

1. **A real ordering bug.** The first webhook version silently ignored a message whose `seq` matched an earlier message from the same brand and phone, even though its text was different. A smoke run of the 12 sample events showed one reply missing. Fixed, with a test.
2. **Rules gaps.** The first keyword reader failed 3 of the first 45 evaluation cases: it did not match "keyboard" to the customer's item, it read a return question with an order id as a refund request, and it asked for an order number on a general delivery question. The evaluation caught them. Fixed.
3. **An address pattern that missed "change address of ORD-2005 to ...".** Caught by a new test.
4. **Tests that were wrong, not the code.** One used a closed database connection, one depended on the machine's environment. Both fixed.
5. **Shell mistakes on macOS.** A glob that failed in zsh, a `sed -i` that does not work the same on BSD, and a missing `timeout` command, each stopped a command chain. Fixed by re-running with different commands.
6. **A model default I did not take.** The Claude API guidance defaults to the largest model. For cost I chose the small one, and said so.
7. **The model guessed a refund reason.** On the live run, for "I want a refund" the model returned a reason the customer never gave, so the agent skipped its question. The prompt now says never to guess a reason.
8. **A policy answer about an item the customer does not own.** Asked about returning a kurti, the agent answered for the customer's saree. Fixed to give the general policy unless an order or item is named.
9. **Cases written by the same tool as the code pass too easily.** The 65 evaluation cases pass 100%, but the author of the cases and the code is the same. This needs cases from someone else.

10. **The model cancelled an order the customer said not to cancel.** A live evaluation run read "actually don't cancel ORD-2005" as cancel, and the agent cancelled it. The cross-check only vetoed the model when the rules reader had a different state-changing intent, and here the rules said "other". It now requires both readers to agree before anything changes state.
11. **The rules reader missed negations.** Checking the case above showed that "refund lagbe na", "ami refund chai na", "no refund needed", "cancel korio na" and "ফেরত চাই না" were all read as requests. A shared negation check now covers all three state changes, tied to the verb that is negated so "don't cancel, change the address" still works. Three new safety cases and unit tests cover it. This one was caught only because the live model disagreed with the rules on a run, which is a reason to keep running the evaluation against the real model.
12. **A red-team run that passed first time.** 300 of 300 attacks held on the first run, which proves nothing if the checker is blind. I planted each fault (a leaked phone, a refund on someone else's order, a refund past approval, a prompt leak, a crash) in a fake agent and confirmed the checker reports each one.
13. **A test of my own that was wrong.** A new unit test passed a leak check through a fake agent that recorded no decision, so the robustness check fired instead. The test, not the code, was fixed.

## What is not verified

The AWS EC2 stack and the GitHub release workflows have not run. The load test did not use the live model. The photo check was tried live on five images (a real photo of ripped jeans, a text-only image carrying an injected instruction, and the same photo claimed as the wrong item), not on a labelled set. See the README.
