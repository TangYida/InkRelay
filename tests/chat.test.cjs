// Run with node --test tests/chat.test.cjs. Exercise the actual standalone page.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '../inkrelay/chat.html'), 'utf8');
const source = html.match(/<script id="protocol">([\s\S]*?)<\/script>/)[1];
const { parseTranscript, composeMessage, appendFile, folderClient } = vm.runInNewContext(
  source + '\n;({ parseTranscript, composeMessage, appendFile, folderClient })',
  { TextEncoder, TextDecoder, Uint8Array, DOMException }
);
const turns = (text, end) => structuredClone(parseTranscript(text, end));
const receipt = id => '\n\n> **InkRelay · 已接收** `' + id + '`\n';
const reply = (id, answer) => '\n**InkRelay · 回复** `' + id + '`\n\n' + answer + '\n\n---\n\n';
const first = 'abcde01234', second = '01234abcde';
const marked = '问题一\n' + receipt(first);
const answer = '上半段\n\n---\n\n下半段';
const complete = marked + reply(first, answer);

test('distinguish pending, acknowledged and answered requests with Markdown rules', () => {
  assert.deepEqual(turns(' \n'), []);
  assert.deepEqual(turns('问题一\n'), [{ question: '问题一', id: '', answer: null }]);
  assert.deepEqual(turns(marked), [{ question: '问题一', id: first, answer: null }]);
  assert.deepEqual(turns(complete + '问题二'), [
    { question: '问题一', id: first, answer },
    { question: '问题二', id: '', answer: null }
  ]);
});

test('text appended during inference belongs to the next receipt exactly once', () => {
  const text = marked + '问题二\n' + reply(first, '答一') + receipt(second) + reply(second, '答二');
  assert.deepEqual(turns(text), [
    { question: '问题一', id: first, answer: '答一' },
    { question: '问题二', id: second, answer: '答二' }
  ]);
});

test('place attachments before the task but after any page directive', () => {
  assert.equal(composeMessage('ls', []), 'ls');
  const files = ['资料/会议.txt', 'a.csv'];
  const body = '附件：资料/会议.txt\n附件：a.csv\n总结';
  assert.equal(composeMessage('总结', files), body);
  for (const header of ['生成网页：邀请.html', '请制作网页: 邀请.html', '/page invite.html']) {
    assert.equal(composeMessage(header + '\n总结', files), header + '\n' + body);
  }
});

// FileSystemWritableFileStream stages writes until close().
function memoryFile(bytes, failWrite = false) {
  return {
    bytes, attempts: 0,
    async getFile() {
      const snapshot = this.bytes.slice();
      return { size: snapshot.length, arrayBuffer: async () => snapshot.buffer };
    },
    async createWritable({ keepExistingData, mode }) {
      assert.equal(keepExistingData, true);
      assert.equal(mode, 'exclusive');
      this.attempts++;
      let staged;
      return {
        write: async ({ type, position, data }) => {
          if (failWrite) throw new Error('write failed');
          assert.equal(type, 'write');
          assert.equal(position, this.bytes.length);
          const suffix = typeof data === 'string' ? new TextEncoder().encode(data) : data;
          staged = new Uint8Array([...this.bytes, ...suffix]);
        },
        close: async () => { this.bytes = staged; },
        abort: async () => {}
      };
    }
  };
}

const encode = text => new TextEncoder().encode(text);
test('append one multiline request while retaining original bytes and newline style', async () => {
  for (const original of ['', complete, '\uFEFF' + complete.replaceAll('\n', '\r\n')]) {
    const before = encode(original);
    const file = memoryFile(before);
    await appendFile(file, before, '请归纳\n分两段');
    assert.deepEqual(file.bytes.slice(0, before.length), before);
    const added = new TextDecoder().decode(file.bytes.slice(before.length));
    assert.equal(added.trim(), original.includes('\r') ? '请归纳\r\n分两段' : '请归纳\n分两段');
    assert.equal(file.attempts, 1);
  }
});

test('reject a stale snapshot even when another edit preserved the file size', async () => {
  const current = encode(complete.replace('问题一', '问题二'));
  const file = memoryFile(current);
  await assert.rejects(appendFile(file, encode(complete), '续写'));
  assert.deepEqual(file.bytes, current);
});

test('a failed write is never silently retried', async () => {
  const before = encode(complete);
  const file = memoryFile(before, true);
  await assert.rejects(appendFile(file, before, '续写'));
  assert.equal(file.attempts, 1);
  assert.deepEqual(file.bytes, before);
});

test('a horizontal rule in the next message does not extend the previous reply', () => {
  for (const question of ['请润色\n---\n正文', '内容\n---', '---\ntitle: 摘要\n---\n正文']) {
    assert.deepEqual(turns(complete + question + '\n'), [
      {question:'问题一', id:first, answer}, {question, id:'', answer:null}
    ]);
  }
});

test('keep a completed reply intact while a multi-section follow-up awaits its receipt', () => {
  const end = complete.trimEnd().length;
  for (const question of ['比较两段\n\n材料一\n\n---\n\n材料二', '一\n\n---\n\n二\n\n---', '---']) {
    assert.deepEqual(turns(complete + question + '\n', end), [
      {question:'问题一', id:first, answer}, {question, id:'', answer:null}
    ]);
  }
});

test('a receipt can disambiguate rules on both sides of a turn after reopening', () => {
  const question = '材料一\n\n---\n\n材料二';
  const end = complete.trimEnd().length;
  const key = 'fe123' + end.toString(16).padStart(5, '0');
  const prior = complete.trimEnd() + '\n' + question + '\n' + receipt(key);
  for (const value of [null, '结论\n\n---\n\n理由']) {
    assert.deepEqual(turns(prior + (value ? reply(key, value) : '')), [
      {question:'问题一', id:first, answer}, {question, id:key, answer:value}
    ]);
  }
  // A legacy random ID that points into prose must not cut the answer.
  assert.equal(turns(complete + '问题二' + receipt('fe12300005'))[0].answer, answer);
});

test('legacy file confirmations stay on one line before a multi-section question', () => {
  const question = '请比较以下两段：\n\n材料一\n\n---\n\n材料二';
  for (const saved of ['已保存「邀请.md」（68 个字符）。', '已确认「邀请.md」中有本次请求的完整正文。']) {
    const text = marked + reply(first, saved) + question + receipt(second) + reply(second, answer);
    assert.deepEqual(turns(text), [
      {question:'问题一', id:first, answer:saved}, {question, id:second, answer}
    ]);
    // A quoted confirmation in a longer new answer is ordinary content.
    const quoted = saved + '\n\n---\n\n继续说明';
    const prefix = marked + reply(first, quoted);
    const key = 'abcd1' + prefix.trimEnd().length.toString(16).padStart(5, '0');
    assert.equal(turns(prefix + question + receipt(key))[0].answer, quoted);
  }
});

test('reject incomplete, oversized or invalid messages and a changed share', async () => {
  for (const [source, input] of [
    ['上一条', '别合并'], [marked, '还在等待'], ['', ' '], ['', '坏\0消息'],
    ['', '长'.repeat(16001)], [' '.repeat(1024*1024 - 40960), '无空间']
  ]) {
    const file = memoryFile(encode(source));
    await assert.rejects(appendFile(file, file.bytes, input));
    assert.equal(file.attempts, 0);
  }
  const file = memoryFile(encode(complete));
  let checks = 0;
  await assert.rejects(appendFile(file, file.bytes, '不应写入', () => {
    if (++checks === 2) throw new Error('share changed');
  }), /share changed/);
  assert.deepEqual(file.bytes, encode(complete));
});

test('standalone page messages reach the unmodified Python watcher and round-trip', async t => {
  const {execFileSync} = require('node:child_process');
  const tmp = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'inkrelay-chat-'));
  t.after(() => fs.rmSync(tmp, {recursive:true, force:true}));
  const root = path.join(tmp, 'Inbox'), inbox = path.join(root, 'prompt.md');
  const run = (mode, ...args) => execFileSync('python3',
    ['-B', '-m', 'inkrelay', mode, root, '--state-dir', path.join(tmp, 'state'), ...args],
    {cwd:path.join(__dirname, '..'), encoding:'utf8'});
  run('init');
  fs.mkdirSync(path.join(root, '资料'));
  fs.writeFileSync(path.join(root, '资料/会议.txt'), '周六下午两点，图书馆一楼。');
  const watch = () => run('watch','--once','--interval','0.1','--backend','demo');
  const read = () => new Uint8Array(fs.readFileSync(inbox));
  // File System Access stand-in: stage the edit, then commit by rename.
  const disk = {
    async getFile() {
      const bytes = read();
      return {size:bytes.length, arrayBuffer:async () => bytes.buffer};
    },
    async createWritable() {
      const staged = inbox + '.tmp';
      fs.copyFileSync(inbox, staged);
      return {
        async write({position, data}) {
          assert.equal(position, fs.statSync(staged).size);
          fs.appendFileSync(staged, data);
        },
        async close() { fs.renameSync(staged, inbox); },
        async abort() { fs.rmSync(staged, {force:true}); }
      };
    }
  };
  function directory(dir) {
    return {
      name:path.basename(dir), kind:'directory',
      async getFileHandle(name) {
        if (name === 'prompt.md') return disk;
        return memoryFile(new Uint8Array(fs.readFileSync(path.join(dir, name))));
      },
      async *entries() {
        for (const entry of fs.readdirSync(dir, {withFileTypes:true}))
          yield [entry.name, entry.isDirectory() ? directory(path.join(dir,entry.name)) : {kind:'file'}];
      }
    };
  }
  const client = await folderClient(directory(root));
  const files = await client.list();
  assert.deepEqual([...files], ['资料/会议.txt']);
  const firstRequest = composeMessage('请概括这份材料。📖\n\n---\n\n分为两点。', files);
  const empty = await client.read();
  assert.equal(empty.text, '');
  await client.send(empty, firstRequest);
  assert.equal(fs.readFileSync(inbox, 'utf8'), firstRequest + '\n');
  assert.match(watch(), /已回复/);
  const followUp = '接着上一轮继续。\n\n---\n\n请列举细节。';
  fs.appendFileSync(inbox, followUp + '\n');
  assert.match(watch(), /已回复/);
  const page = composeMessage('生成网页：邀请.html\n制作邀请函。', ['资料/会议.txt']);
  await client.send(await client.read(), page);
  assert.match(watch(), /已回复/);
  assert.match(watch(), /空闲/);
  const log = turns((await client.read()).text);
  assert.deepEqual(log.map(item => item.question), [firstRequest, followUp, page]);
  assert.ok(log[0].answer.endsWith(firstRequest));
  assert.match(log[0].answer, /引用资料 1 份/);
  assert.match(log[1].answer, /历史对话 1 轮/);
  assert.match(log[2].answer, /已保存「邀请.html」/);
  assert.match(fs.readFileSync(path.join(root, '邀请.html'),'utf8'), /历史对话 2 轮，引用资料 1 份/);
  const prior = await client.read();
  fs.writeFileSync(path.join(root, '.inkrelay-id'), '0'.repeat(32));
  await assert.rejects(client.send(prior, '不可投递到另一个目录'), /标记/);
  assert.deepEqual(read(), prior.bytes);
});
