"""Tiny web UI for Dukaan Desk. Run: python3 server.py  then open http://127.0.0.1:8080"""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from dukaan_desk import Shop

SHOP = Shop()
COUNTER = [0]

PAGE = """<!doctype html><meta charset=utf-8><title>Dukaan Desk</title>
<style>body{font:15px system-ui;margin:0;background:#f4f1ea;color:#222}header{background:#1b5e20;color:#fff;padding:12px 20px}
main{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:16px}section{background:#fff;border-radius:8px;padding:12px;box-shadow:0 1px 3px #0003}
h2{margin:0 0 8px;font-size:16px}.b{padding:6px 10px;border-radius:8px;margin:4px 0;max-width:90%}.me{background:#dcf8c6;margin-left:auto}.bot{background:#eee}
input,select,button{font:inherit;padding:6px}input[type=text]{width:60%}table{width:100%;border-collapse:collapse}td,th{border-bottom:1px solid #eee;padding:3px;text-align:left}
.pend{background:#fff3cd;padding:6px;border-radius:6px;margin:4px 0}pre{font-size:12px;max-height:200px;overflow:auto;background:#fafafa}</style>
<header><b>Dukaan Desk</b> &nbsp; order-to-bill agent for a kirana shop (rule-based, no LLM)</header>
<main><section><h2>Customer chat</h2><select id=c></select><div id=chat style="min-height:200px"></div>
<input type=text id=t placeholder="2 kilo chawal aur 1 maggi udhaar me"><button onclick=send()>Send</button></section>
<section><h2>Owner: approvals</h2><div id=ap></div><h2>Stock</h2><table id=st></table></section>
<section><h2>Customers and balances</h2><table id=cu></table><h2>Reorder notes</h2><div id=ro></div></section>
<section><h2>Agent trace (plan, tool calls, observations)</h2><pre id=tr></pre></section></main>
<script>
let shown=0;
async function api(p,b){const r=await fetch(p,b?{method:'POST',body:JSON.stringify(b)}:{});return r.json()}
async function send(){const t=document.getElementById('t').value;if(!t)return;const c=document.getElementById('c').value;
 addMsg(t,'me');document.getElementById('t').value='';await api('/api/message',{customer:c,text:t});refresh()}
function addMsg(t,k){const d=document.createElement('div');d.className='b '+k;d.textContent=t;document.getElementById('chat').appendChild(d)}
async function act(id,a){await api('/api/'+a,{id});refresh()}
async function refresh(){const s=await api('/api/state');const sel=document.getElementById('c');
 if(!sel.options.length)s.customers.forEach(c=>sel.add(new Option(c.name+' ('+c.id+')',c.id)));
 s.outbox.slice(shown).forEach(o=>addMsg('['+o.to.slice(-4)+'] '+o.text,'bot'));shown=s.outbox.length;
 document.getElementById('ap').innerHTML=s.approvals.map(a=>'<div class=pend>#'+a.id+' '+a.kind+' from '+a.customer+': '+a.why+' ['+a.state+']'+(a.state=='pending'?' <button onclick="act('+a.id+',\\'approve\\')">Approve</button> <button onclick="act('+a.id+',\\'reject\\')">Reject</button>':'')+'</div>').join('')||'none pending';
 document.getElementById('st').innerHTML='<tr><th>Item<th>Stock<th>Price</tr>'+Object.values(s.stock).map(i=>'<tr><td>'+i.name+'<td>'+i.stock+' '+i.unit+'<td>Rs '+i.price).join('');
 document.getElementById('cu').innerHTML='<tr><th>Name<th>Balance<th>Limit</tr>'+s.customers.map(c=>'<tr><td>'+c.name+'<td>Rs '+c.balance+'<td>Rs '+c.limit).join('');
 document.getElementById('ro').textContent=Object.values(s.reorder).join('; ')||'none';
 document.getElementById('tr').textContent=s.trace.map(e=>e.msg_id+' '+e.tool+' '+JSON.stringify(e.args)+' => '+JSON.stringify(e.result)).join('\\n')}
refresh();
</script>"""


class H(BaseHTTPRequestHandler):
    def _send(self, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(200)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/api/state":
            self._send(json.dumps(SHOP.snapshot(), default=str))
        else:
            self._send(PAGE, "text/html")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/api/message":
            COUNTER[0] += 1
            r = SHOP.handle_message(body["customer"], body["text"], f"ui-{COUNTER[0]}")
        elif self.path == "/api/approve":
            r = SHOP.approve(int(body["id"]))
        elif self.path == "/api/reject":
            r = SHOP.reject(int(body["id"]))
        else:
            r = {"error": "unknown"}
        self._send(json.dumps(r, default=str))

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    print(f"Dukaan Desk on http://127.0.0.1:{port}")
    HTTPServer(("127.0.0.1", port), H).serve_forever()
