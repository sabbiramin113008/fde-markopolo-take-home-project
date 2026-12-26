# AI tools used, and where they were wrong

**Draft for the author to confirm and edit before sending. It is written from the build log.**

## Tools

1. Claude Code (Claude Sonnet 5.5) wrote most of the code, tests, evaluation cases, deployment files and these documents, working from the assignment and my instructions. I set the design (deterministic core, model only reads the message), reviewed the output, and decided what to build next.
2. In the product, the language model reads each message into a fixed record. Code makes every decision, and every reply is a fixed template. The default reading model is `claude-haiku-5-5`, chosen for the cost limit. It has been run with a live key: 65 of 65 evaluation cases passed on the latest live run and the measured cost is about USD 0.00013 a message. Earlier live runs each failed one case (items 7 and 10 below), so one clean run is weak evidence and the evaluation should be run against the real model more than once.
3. The same tool also built the bonus work: a per-brand dashboard with alerts, an automated red-team run, and a photo check for damaged-item claims. Each is described in the README and in its own `submission/` document. I decided the safety rules for each (the photo check can only make things stricter, and a person still approves every photo refund).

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

14. **The demo chat broke after the first message and showed the word "null".** The page script removed its "no messages yet" element on the first send, then looked the element up by id when you switched brand or sender, and got nothing back. The next send then crashed. I found this by using the live page myself and spotting it in a screenshot, not from the automated tests. Fixed by keeping a reference to the element. My first regression test passed on the broken code too, because my fake page was more forgiving than a real browser. I made the fake page behave like a browser and confirmed the test then fails on the old code.
15. **I shipped a photo check that the public demo could not reach.** The agent accepted photos, but the demo page had no way to send one, and the demo's agent had no refund ledger, so a photo claim always ended in "a person will look". Unit tests did not show this. A live call after deploy did. The demo now has its own ledger that cannot pay anyone and holds every refund for a person.
16. **Three new tests that never ran.** I added them after the `if __name__ == "__main__"` block of a test file, so Python never collected them, and the suite still said OK. I saw it because the test count did not go up. Fixed, and the count now matches.
17. **The sample photo cannot show a confirmed damage claim.** I bundled a licensed photo of torn jeans, but the demo customers own a saree and a kurti, so the model correctly says "wrong item". I could not find a licensed photo of a torn saree. The page says this next to the buttons. A confirmed claim needs the reviewer to upload a matching photo.
18. **Searching for a licensed image.** My first idea was to reuse the ripped-jeans photo from the earlier test. I did not know its licence, so I did not put it in the repo and chose a photo with a known licence (CC BY-SA 4.0, credited on the page and in the code).

19. **A final review against the brief found more, all made by the AI tool.** I asked a second review pass to check every line of the brief against the repository and the live server. It found:
    1. `GET /events/{id}` returned a customer's reply to anyone, with no key, which breaks "no customer may see another's data". Event ids can be guessed. It now needs an approver key for that brand.
    2. My own smoke tests had left HR's sample events in the live database, so a reviewer replaying `events.jsonl` would get "ignored" with no reply. I emptied the live main database before submission, with a backup kept on the server.
    3. The postmortem said a daily reconciliation and a duplicate-refund alert existed. The reconciliation function existed but nothing called it. It now runs every 15 minutes and raises a dashboard alert, and the postmortem says what is and is not built.
    4. The postmortem said the incident tests run in CI against the client's mock. CI cannot reach the mock. The wording is corrected, and a new test kills the real service with SIGKILL mid-refund (`submission/12`), because the "kill your service" requirement had only been simulated inside one process.
    5. The client message still said photos are not judged, after the photo check was built.
    6. A Banglish and Bangla refund reply said "5-7 working days working day e". A new test catches repeated phrases in every language.
    7. Releases to the live server were not gated. The script uploaded the working directory, including uncommitted changes, and ran no tests. It now refuses uncommitted code and runs the tests first. The CI release job still points at an EC2 server that does not exist, so I added a Lightsail job that is untested until the SSH secret is set.
    8. The webhook had no authentication and no rate limit. It now has an optional signature check and a per-address limit. Both are left off on the live demo so reviewers can post raw sample lines.
    9. Held out-of-order messages only released when the same customer wrote again. A background sweep now releases them.

## What is not verified

The AWS EC2 stack, the Lightsail CloudFormation template as a stack, and the GitHub release workflows (including the new Lightsail job) have not run. The crash test kills only the service process, not the disk or the host. The load test did not use the live model. The photo check was tried live on a handful of images (a real photo of ripped jeans against four different claimed items, and a text-only image carrying an injected instruction), not on a labelled set, so there are no accuracy figures. I have not run the photo path live with a matching damage photo through to the approver page. Bangla voice messages are not handled. The live main database still holds a few leftover test events from my smoke checks. See the README.
