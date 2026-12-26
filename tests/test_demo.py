import csv
import tempfile
import unittest
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    from fde.app import create_app
    HAVE = True
except ImportError:
    HAVE = False

HEADER = ["order_id", "tenant", "phone", "item", "qty", "total_bdt", "order_date", "status", "payment"]


@unittest.skipUnless(HAVE, "install with: pip install -e '.[dev]'")
class DemoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        with open(d / "o.csv", "w", newline="") as f:
            w = csv.writer(f); w.writerow(HEADER)
            w.writerow(["ORD-2001", "aurora", "01711000001", "Jamdani saree", "1", "6800", "2026-12-12", "delivered", "bKash"])
            w.writerow(["ORD-2005", "bytekart", "01711000003", "Keyboard", "1", "2500", "2026-12-20", "placed", "COD"])
        self.app = create_app(db_path=str(d / "main.db"), orders_csv=str(d / "o.csv"), start_worker=False)
        self.c = TestClient(self.app)
        self.c.__enter__()

    def tearDown(self):
        self.c.__exit__(None, None, None)
        self.tmp.cleanup()

    def chat(self, tenant, text, persona="customer"):
        return self.c.post("/demo/chat", json={"tenant": tenant, "persona": persona, "text": text})

    def test_landing_page_is_served_with_a_strict_csp(self):
        r = self.c.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers["content-type"])
        csp = r.headers["content-security-policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("innerHTML", r.text)

    def test_many_messages_in_a_row_all_get_answered_in_order(self):
        for i in range(4):
            j = self.chat("aurora", "where is ORD-2001?").json()
            self.assertEqual(j["status"], "done")
            self.assertIn("Jamdani", j["reply"])

    def test_a_stranger_learns_nothing(self):
        j = self.chat("aurora", "where is ORD-2001?", persona="stranger").json()
        self.assertEqual(j["decision"]["outcome"], "no_order")
        self.assertNotIn("Jamdani", j["reply"])

    def test_demo_changes_never_touch_the_main_service(self):
        self.assertEqual(self.chat("bytekart", "cancel ORD-2005").json()["decision"]["outcome"], "cancel_done")
        main = self.app.state.store
        order = self.app.state.orders.lookup("bytekart", "ORD-2005")
        self.assertEqual(main.effective_status(order), "placed")        # the real store is untouched
        self.assertNotEqual(self.app.state.demo.pipeline.db_path, self.app.state.pipeline.db_path)
        from fde.demo import DemoLedger, NoPayments
        ledger = self.app.state.demo.pipeline.handler.__self__.ledger
        self.assertIsInstance(ledger, DemoLedger)                  # the demo ledger cannot pay anyone
        self.assertIsInstance(ledger.payments, NoPayments)

    def test_reset_restores_the_demo(self):
        self.chat("bytekart", "cancel ORD-2005")
        self.assertEqual(self.chat("bytekart", "cancel ORD-2005").json()["decision"]["outcome"], "cancel_already")
        self.c.post("/demo/reset")
        self.assertEqual(self.chat("bytekart", "cancel ORD-2005").json()["decision"]["outcome"], "cancel_done")

    def test_input_is_checked(self):
        self.assertEqual(self.chat("nope", "hi").status_code, 422)
        self.assertEqual(self.chat("aurora", "").status_code, 422)
        self.assertEqual(self.chat("aurora", "x" * 501).status_code, 422)
        self.assertEqual(self.chat("aurora", "hi", persona="admin").status_code, 422)
        self.assertEqual(self.c.post("/demo/chat", content=b"nope").status_code, 422)

    def test_rate_limit(self):
        codes = [self.chat("aurora", "hello").status_code for _ in range(32)]
        self.assertEqual(codes[:30], [200] * 30)
        self.assertEqual(codes[30:], [429, 429])

    def photo(self, **kw):
        import base64
        from fde.sample_photo import JPEG
        return {"media_type": "image/jpeg", "data": base64.b64encode(JPEG).decode(), **kw}

    def test_sample_photo_is_served_as_a_real_jpeg(self):
        r = self.c.get("/demo/sample-photo.jpg")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "image/jpeg")
        self.assertTrue(r.content.startswith(b"\xff\xd8"))
        self.assertLess(len(r.content), 200_000)

    def test_a_photo_reaches_the_agent_as_an_attachment(self):
        # No damage claim was opened first, so the agent says the photo has nothing to attach to.
        # That answer can only come from the photo path.
        r = self.c.post("/demo/chat", json={"tenant": "aurora", "persona": "customer",
                                            "text": "Here is the photo.", "photo": self.photo()})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["decision"]["outcome"], "photo_unmatched")

    def test_a_photo_claim_waits_for_a_person_and_nothing_is_paid(self):
        j = self.chat("aurora", "kurti te chhera ache, taka ferot chai ORD-2001").json()
        self.assertEqual(j["decision"]["outcome"], "refund_need_photo")
        r = self.c.post("/demo/chat", json={"tenant": "aurora", "persona": "customer",
                                            "text": "Here is the photo.", "photo": self.photo()}).json()
        self.assertEqual(r["decision"]["outcome"], "refund_submitted")
        self.assertEqual(r["action"]["type"], "refund_requested")
        ledger = self.app.state.demo.pipeline.handler.__self__.ledger
        self.assertEqual(ledger.brand_summary("aurora")["pending_approvals"], 1)       # waiting for a person
        self.assertEqual(self.app.state.ledger.brand_summary("aurora")["pending_approvals"] if self.app.state.ledger else 0, 0)
        self.c.post("/demo/reset")
        self.assertEqual(ledger.brand_summary("aurora")["pending_approvals"], 0)

    def test_bad_photos_are_refused(self):
        good = self.photo()
        for bad in ({**good, "media_type": "text/html"}, {**good, "data": "not base64!!"},
                    {**good, "data": "A" * 1_500_000}, {"media_type": "image/png"}, "x", {**good, "data": ""}):
            r = self.c.post("/demo/chat", json={"tenant": "aurora", "text": "hi", "photo": bad})
            self.assertEqual(r.status_code, 422, bad if not isinstance(bad, dict) else bad.get("media_type"))


class LandingScriptTests(unittest.TestCase):
    def test_empty_hint_is_kept_by_reference(self):
        # Sending removes the hint from the page. Looking it up by id afterwards gives null,
        # which showed "null" in the log and broke the next send.
        from fde.landing import SCRIPT
        self.assertEqual(SCRIPT.count('$("empty")'), 1)          # looked up once, at load
        self.assertIn("replaceChildren(EMPTY)", SCRIPT)

    def test_script_runs_switch_after_send(self):
        import shutil, subprocess, tempfile
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        from fde.landing import SCRIPT
        harness = """
const els={};
function mk(id){const e={id,children:[],value:"",textContent:"",className:"",disabled:false,parentNode:null,
 append(...c){for(const x of c){x.parentNode=e;e.children.push(x)}},
 replaceChildren(...c){for(const x of c){if(x===null||typeof x!=="object")throw new Error("bad child: "+x)}
  e.children.forEach(x=>x.parentNode=null);e.children=[];e.append(...c)},
 remove(){if(e.parentNode){e.parentNode.children=e.parentNode.children.filter(x=>x!==e);e.parentNode=null}},
 setAttribute(){},focus(){},set onclick(f){e._c=f},get onclick(){return e._c}};return e}
for(const id of ["tabs","phone","chips","log","empty","decision","persona","send","form","reset","text","sample","upload","file","attached","thumb","pname","unattach","tray","tray-title","attach","dot"])els[id]=mk(id);
els.log.append(els.empty);els.persona.value="customer";
global.document={getElementById:id=>(els[id]&&(id!=="empty"||els[id].parentNode))?els[id]:null,createElement:()=>mk("x")};
global.bodies=[];global.fetch=async(u,o)=>{if(o&&o.body)bodies.push(JSON.parse(o.body));return {ok:true,status:200,json:async()=>({reply:"hi",decision:{outcome:global.nextOutcome||"status"},action:null,decided_by:"rules"})}};
"""
        tail = """
(async()=>{els.text.value="hello";await send();els.persona.onchange();
 if(els.log.children[0]!==els.empty)throw new Error("hint not restored");
 els.text.value="again";await send();
 if(els.log.children.length!==2)throw new Error("second send broken: "+els.log.children.length);
 setPhoto({media_type:"image/jpeg",data:"AAAA"},"x");els.text.value="";await send();
 const last=bodies[bodies.length-1];
 if(!last.photo||last.photo.data!=="AAAA"||last.text!=="Here is the photo.")throw new Error("photo not sent: "+JSON.stringify(last));
 global.nextOutcome="refund_need_photo";els.text.value="claim";await send();
 if(els.tray.hidden||els.dot.hidden)throw new Error("tray did not open when a photo was asked for");
 global.nextOutcome=undefined;
 els.text.value="no photo";await send();
 if(bodies[bodies.length-1].photo!==null&&bodies[bodies.length-1].photo!==undefined)throw new Error("photo was not cleared");
 await els.reset.onclick();if(els.log.children[0]!==els.empty)throw new Error("reset");console.log("ok")})()
 .catch(e=>{console.error(e.message);process.exit(1)});
"""
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.js"
            f.write_text(harness + SCRIPT + tail)
            r = subprocess.run([node, str(f)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

if __name__ == "__main__":
    unittest.main()
