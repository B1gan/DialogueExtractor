#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""客服对话信息提取 —— 本地网页版入口（打包成 exe 后双击即用）。

双击后启动一个只监听 127.0.0.1 的本地服务器并自动打开浏览器。网页上可以拖拽上传
对话 JSON，实时看到逐条解析进度，完成后直接在页面里看按客服归纳的结果，
并下载结构化 JSON 和周报 Markdown。

只对本机开放（127.0.0.1），不接受外部网络访问；核心逻辑复用 extract.py / report.py。
"""
import json
import socket
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import extract
import report as report_mod

JOBS = {}
JOBS_LOCK = threading.Lock()


def run_job(job_id, conversations, backend, filename):
    job = JOBS[job_id]
    try:
        validator = extract.load_validator()
    except Exception as e:  # noqa: BLE001
        with JOBS_LOCK:
            job["status"] = "error"
            job["error"] = f"无法加载校验器：{e}"
        return

    results, failures = [], []
    for i, conv in enumerate(conversations, 1):
        with JOBS_LOCK:
            job["done"] = i - 1
            job["current"] = conv.get("id", "?")
        try:
            results.append(extract.run_one(conv, backend, validator))
        except Exception as e:  # noqa: BLE001
            failures.append({"id": conv.get("id"), "error": str(e)})

    report_md = report_mod.build_report(results, source_name=filename)
    with JOBS_LOCK:
        job["done"] = len(conversations)
        job["results"] = results
        job["failures"] = failures
        job["report"] = report_md
        job["status"] = "done"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静默，不往控制台刷请求日志
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._send(200, INDEX_HTML, "text/html; charset=utf-8")
        elif parsed.path == "/api/progress":
            self._progress(parse_qs(parsed.query))
        elif parsed.path == "/api/result":
            self._result(parse_qs(parsed.query))
        else:
            self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        if urlparse(self.path).path != "/api/extract":
            self._send(404, json.dumps({"error": "not found"}))
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            conversations = payload["conversations"]
            backend = payload.get("backend", "mock")
            filename = payload.get("filename", "")
        except Exception as e:  # noqa: BLE001
            self._send(400, json.dumps({"error": f"请求解析失败：{e}"}))
            return

        if not isinstance(conversations, list) or not conversations:
            self._send(400, json.dumps({"error": "文件必须是非空的 JSON 数组"}))
            return
        for i, c in enumerate(conversations):
            missing = [k for k in ("id", "channel", "agent", "turns") if k not in c]
            if missing:
                self._send(400, json.dumps(
                    {"error": f"第 {i+1} 条对话缺少字段：{'、'.join(missing)}"}))
                return

        job_id = uuid.uuid4().hex
        JOBS[job_id] = {"status": "running", "done": 0,
                        "total": len(conversations), "current": None}
        threading.Thread(target=run_job,
                         args=(job_id, conversations, backend, filename),
                         daemon=True).start()
        self._send(200, json.dumps({"job": job_id, "total": len(conversations)}))

    def _progress(self, q):
        job = JOBS.get(q.get("job", [""])[0])
        if not job:
            self._send(404, json.dumps({"error": "任务不存在"}))
            return
        with JOBS_LOCK:
            self._send(200, json.dumps({
                "status": job["status"], "done": job["done"],
                "total": job["total"], "current": job.get("current"),
                "error": job.get("error"),
            }))

    def _result(self, q):
        job = JOBS.get(q.get("job", [""])[0])
        if not job or job["status"] != "done":
            self._send(404, json.dumps({"error": "结果尚未就绪"}))
            return
        self._send(200, json.dumps({
            "results": job["results"], "failures": job["failures"],
            "report": job["report"],
        }, ensure_ascii=False))


def find_free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main():
    port = find_free_port()
    url = f"http://127.0.0.1:{port}/"
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("=" * 52)
    print("  客服对话信息提取 · 本地网页版")
    print("=" * 52)
    print(f"\n服务已启动，正在打开浏览器：{url}")
    print("（如未自动打开，请手动复制上面的地址到浏览器）")
    print("\n关闭此窗口即可停止服务。\n")
    threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>客服对话信息提取</title>
<style>
  * { box-sizing: border-box; }
  body { margin: 0; background: #f4f5f7; color: #1f2329;
         font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }
  .wrap { max-width: 920px; margin: 0 auto; padding: 32px 20px 60px; }
  h1 { font-size: 24px; margin: 0 0 6px; }
  .sub { color: #646a73; margin: 0 0 24px; font-size: 14px; }
  .card { background: #fff; border-radius: 10px; padding: 24px;
          box-shadow: 0 1px 3px rgba(0,0,0,.06); margin-bottom: 20px; }
  .drop { border: 2px dashed #c5cad3; border-radius: 10px; padding: 44px 20px;
          text-align: center; transition: .15s; cursor: pointer; }
  .drop.over { border-color: #3370ff; background: #f0f5ff; }
  .drop p { margin: 6px 0; }
  .drop .hint { color: #8a9099; font-size: 13px; }
  .link { color: #3370ff; cursor: pointer; }
  .backend { margin-top: 16px; font-size: 14px; color: #41464d; }
  .backend label { margin-right: 18px; cursor: pointer; }
  .hidden { display: none; }
  .bar { height: 10px; background: #e8eaed; border-radius: 6px; overflow: hidden; }
  .bar > div { height: 100%; width: 0; background: #3370ff; transition: width .2s; }
  .ptext { margin: 12px 0 0; font-size: 14px; color: #41464d; }
  .stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px,1fr));
               gap: 12px; margin: 4px 0 18px; }
  .stat { background: #f7f8fa; border-radius: 8px; padding: 14px 16px; }
  .stat .n { font-size: 24px; font-weight: 600; }
  .stat .l { font-size: 12px; color: #8a9099; margin-top: 2px; }
  .stat.warn .n { color: #d83931; }
  .btn { display: inline-block; background: #3370ff; color: #fff; border: none;
         padding: 9px 18px; border-radius: 6px; font-size: 14px; cursor: pointer;
         margin-right: 10px; text-decoration: none; }
  .btn.ghost { background: #fff; color: #3370ff; border: 1px solid #c5cad3; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 8px; }
  th, td { border: 1px solid #e8eaed; padding: 7px 9px; text-align: left;
           vertical-align: top; }
  th { background: #f7f8fa; font-weight: 600; }
  tr.warn td:first-child { color: #d83931; font-weight: 600; }
  h2 { font-size: 17px; margin: 26px 0 8px; }
  h3 { font-size: 15px; margin: 18px 0 4px; color: #41464d; }
  .err { color: #d83931; font-size: 14px; margin-top: 10px; }
  .agent-head { font-weight: 600; margin: 16px 0 4px; }
  .tag { color: #d83931; }
</style>
</head>
<body>
<div class="wrap">
  <h1>客服对话信息提取</h1>
  <p class="sub">拖入一份客服对话 JSON，自动提取结构化数据，并生成按客服归纳异常的周报。</p>

  <div class="card" id="uploadCard">
    <div class="drop" id="drop">
      <p>把对话 JSON 文件拖到这里，或 <span class="link" id="pick">点击选择文件</span></p>
      <p class="hint">格式：JSON 数组，每条含 id / channel / agent / turns</p>
      <input type="file" id="file" accept=".json,application/json" hidden>
    </div>
    <div class="backend">
      提取后端：
      <label><input type="radio" name="be" value="cli" checked> 真实 LLM（需本机 claude CLI）</label>
      <label><input type="radio" name="be" value="mock"> 离线 mock（演示，秒出）</label>
    </div>
    <div class="err hidden" id="upErr"></div>
  </div>

  <div class="card hidden" id="progCard">
    <div class="bar"><div id="fill"></div></div>
    <p class="ptext" id="ptext">准备中…</p>
  </div>

  <div class="card hidden" id="resCard"></div>
</div>

<script>
const $ = s => document.querySelector(s);
const drop = $('#drop'), fileInput = $('#file');

$('#pick').onclick = () => fileInput.click();
fileInput.onchange = e => { if (e.target.files[0]) handleFile(e.target.files[0]); };
['dragenter','dragover'].forEach(ev => drop.addEventListener(ev, e => {
  e.preventDefault(); drop.classList.add('over');
}));
['dragleave','drop'].forEach(ev => drop.addEventListener(ev, e => {
  e.preventDefault(); drop.classList.remove('over');
}));
drop.addEventListener('drop', e => {
  const f = e.dataTransfer.files[0]; if (f) handleFile(f);
});

function showErr(msg) { const el = $('#upErr'); el.textContent = msg; el.classList.remove('hidden'); }

async function handleFile(file) {
  $('#upErr').classList.add('hidden');
  let conversations;
  try {
    conversations = JSON.parse(await file.text());
  } catch (e) { showErr('不是合法的 JSON 文件：' + e.message); return; }
  if (!Array.isArray(conversations) || !conversations.length) {
    showErr('文件必须是非空的 JSON 数组'); return;
  }
  const backend = document.querySelector('input[name=be]:checked').value;

  let res;
  try {
    res = await fetch('/api/extract', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({conversations, backend, filename: file.name}),
    }).then(r => r.json());
  } catch (e) { showErr('提交失败：' + e.message); return; }
  if (res.error) { showErr(res.error); return; }

  $('#progCard').classList.remove('hidden');
  $('#resCard').classList.add('hidden');
  poll(res.job, res.total, backend);
}

function poll(job, total, backend) {
  const note = backend === 'cli' ? '（真实 LLM 逐条调用，每条约十几秒）' : '';
  const timer = setInterval(async () => {
    let p;
    try { p = await fetch('/api/progress?job=' + job).then(r => r.json()); }
    catch (e) { return; }
    if (p.error) { clearInterval(timer); showErr(p.error); return; }
    const pct = total ? Math.round(p.done / total * 100) : 0;
    $('#fill').style.width = pct + '%';
    $('#ptext').textContent = p.status === 'done'
      ? `解析完成：${p.done}/${total}`
      : `正在解析 ${p.current || ''}（${p.done}/${total}）${note}`;
    if (p.status === 'done') { clearInterval(timer); loadResult(job); }
    if (p.status === 'error') { clearInterval(timer); showErr(p.error || '解析出错'); }
  }, 500);
}

const STATUS_CN = {resolved:'已解决', partially_resolved:'部分解决', pending:'待跟进',
  unresolved:'未解决', abandoned:'用户放弃', no_request:'无诉求'};
const SENTI_CN = {positive:'正面', neutral:'中性', negative:'负面', very_negative:'强烈负面'};
const UNRESOLVED = new Set(['partially_resolved','pending','unresolved','abandoned']);
const BAD = new Set(['negative','very_negative']);
const isUnresolved = r => UNRESOLVED.has(r.overall_resolution_status);
const isUnhappy = r => BAD.has(r.user_sentiment);
const isAbnormal = r => isUnresolved(r) || isUnhappy(r);
const esc = s => String(s).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const cats = r => r.intents.map(i => i.category).join('；');
const summ = r => r.intents.map(i => i.summary).join('；');
const reso = r => r.intents.map(i => i.resolution).join('；');

async function loadResult(job) {
  const data = await fetch('/api/result?job=' + job).then(r => r.json());
  const results = data.results, failures = data.failures || [];
  const abnormal = results.filter(isAbnormal);
  const resolved = results.filter(r => r.overall_resolution_status === 'resolved').length;

  // 按客服分组
  const byAgent = {};
  results.forEach(r => { (byAgent[r.agent_name] = byAgent[r.agent_name] || []).push(r); });
  const agents = Object.keys(byAgent).sort((a,b) => byAgent[b].length - byAgent[a].length);

  let h = '<h2>提取结果</h2>';
  h += '<div class="stat-grid">';
  h += stat(results.length, '对话总数');
  h += stat(resolved, '已解决');
  h += stat(abnormal.length, '异常对话', true);
  h += stat(failures.length, '提取失败', failures.length > 0);
  h += '</div>';

  h += `<button class="btn" id="dlJson">下载结构化 JSON</button>`;
  h += `<button class="btn ghost" id="dlReport">下载周报 Markdown</button>`;

  h += '<h2>各客服异常对话</h2>';
  if (!abnormal.length) {
    h += '<p>本批没有异常对话，所有问题均已闭环且顾客情绪正常。</p>';
  } else {
    agents.forEach(a => {
      const ab = byAgent[a].filter(isAbnormal);
      if (!ab.length) return;
      h += `<div class="agent-head">${esc(a)}（${ab.length} 条异常）</div>`;
      h += '<table><tr><th>对话</th><th>渠道</th><th>诉求</th><th>客服处理</th><th>异常原因</th></tr>';
      ab.forEach(r => {
        const reasons = [];
        if (isUnresolved(r)) reasons.push('问题未闭环（' + (STATUS_CN[r.overall_resolution_status]||r.overall_resolution_status) + '）');
        if (isUnhappy(r)) reasons.push('结束时情绪' + (SENTI_CN[r.user_sentiment]||r.user_sentiment));
        h += `<tr><td>${esc(r.conversation_id)}</td><td>${esc(r.channel)}</td>`
          + `<td>${esc(cats(r))}：${esc(summ(r))}</td><td>${esc(reso(r))}</td>`
          + `<td class="tag">${esc(reasons.join('；'))}</td></tr>`;
      });
      h += '</table>';
    });
  }

  h += '<h2>全部对话明细</h2>';
  h += '<table><tr><th></th><th>对话</th><th>渠道</th><th>客服</th><th>诉求</th><th>处理</th><th>状态</th><th>结束情绪</th></tr>';
  results.forEach(r => {
    const warn = isAbnormal(r);
    h += `<tr class="${warn?'warn':''}"><td>${warn?'⚠':''}</td>`
      + `<td>${esc(r.conversation_id)}</td><td>${esc(r.channel)}</td><td>${esc(r.agent_name)}</td>`
      + `<td>${esc(cats(r))}：${esc(summ(r))}</td><td>${esc(reso(r))}</td>`
      + `<td>${esc(STATUS_CN[r.overall_resolution_status]||r.overall_resolution_status)}</td>`
      + `<td>${esc(SENTI_CN[r.user_sentiment]||r.user_sentiment)}</td></tr>`;
  });
  h += '</table>';

  const card = $('#resCard');
  card.innerHTML = h;
  card.classList.remove('hidden');

  $('#dlJson').onclick = () => download(
    JSON.stringify(results, null, 2), 'extracted.json', 'application/json');
  $('#dlReport').onclick = () => download(
    data.report, 'report.md', 'text/markdown');
}

function stat(n, label, warn) {
  return `<div class="stat${warn?' warn':''}"><div class="n">${n}</div><div class="l">${label}</div></div>`;
}
function download(content, name, type) {
  const blob = new Blob([content], {type: type + ';charset=utf-8'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = name; a.click();
  URL.revokeObjectURL(a.href);
}
</script>
</body>
</html>"""


if __name__ == "__main__":
    main()
