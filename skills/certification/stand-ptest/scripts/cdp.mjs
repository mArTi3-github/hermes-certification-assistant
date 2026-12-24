#!/usr/bin/env node
// Минимальный CDP-драйвер для ВИДИМОГО (не headless) Chrome. Node 22+ (встроенный WebSocket).
// Порт — флаг Chrome --remote-debugging-port=<порт>; адрес страницы — http://127.0.0.1:<порт>/json/list.
//
//   node cdp.mjs <порт> goto <url> [waitMs]
//   node cdp.mjs <порт> eval '<js>'
//   node cdp.mjs <порт> evalnet '<js>'                  — eval + журнал XHR (метод, URL, статус)
//   node cdp.mjs <порт> click <x> <y>
//   node cdp.mjs <порт> drag <x1> <y1> <x2> <y2> [шагов]  — протяжка мышью (в т.ч. ручка столбца таблицы)
//   node cdp.mjs <порт> inserttext '<текст>'             — печать в сфокусированное поле (реальные события ввода)
//   node cdp.mjs <порт> key <Tab|Enter|Escape|Backspace>
//   node cdp.mjs <порт> shot <file.png>                  — снимок содержимого вкладки
//   node cdp.mjs <порт> setcookie <domain> <name> <value> [httponly]
//   node cdp.mjs <порт> waitdialog <accept|keep> <reload|noreload> [мс]  — ждать JS-диалог (alert/confirm)
//   node cdp.mjs <порт> dialog <accept|dismiss>          — закрыть уже открытый JS-диалог
//   node cdp.mjs <порт> targets
//
// Примеры:
//   node cdp.mjs 9333 goto "https://<host>/#/<route>" 6000
//   node cdp.mjs 9333 eval "document.title"
//   node cdp.mjs 9333 shot /tmp/shot.png
//   node cdp.mjs 9333 setcookie <host> sessionid <значение> httponly
const [port, cmd, ...args] = process.argv.slice(2);
const base = `http://127.0.0.1:${port}`;

async function pageTarget() {
  const list = await (await fetch(`${base}/json/list`)).json();
  const pages = list.filter(t => t.type === 'page');
  const t = pages.find(p => p.url && !p.url.startsWith('devtools://')) || pages[0];
  if (!t) throw new Error('нет page-таргета: ' + JSON.stringify(list.map(x => [x.type, x.url])));
  return t;
}

async function cdp(ws, method, params = {}, timeoutMs = 30000) {
  const id = (cdp.n = (cdp.n || 0) + 1);
  ws.send(JSON.stringify({ id, method, params }));
  return await new Promise((res, rej) => {
    const to = setTimeout(() => rej(new Error('timeout ' + method)), timeoutMs);
    const on = ev => {
      let m; try { m = JSON.parse(ev.data); } catch { return; }
      if (m.id === id) { clearTimeout(to); ws.removeEventListener('message', on); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); }
    };
    ws.addEventListener('message', on);
  });
}

async function main() {
  if (cmd === 'targets') {
    const list = await (await fetch(`${base}/json/list`)).json();
    console.log(list.map(t => `${t.type}\t${t.title}\t${t.url}`).join('\n'));
    return;
  }
  const t = await pageTarget();
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error('ws error')); });
  if (cmd === 'goto') {
    const url = args[0]; const wait = Number(args[1] || 2500);
    await cdp(ws, 'Page.enable');
    await cdp(ws, 'Page.navigate', { url });
    await new Promise(r => setTimeout(r, wait));
    console.log('ok ' + url);
  } else if (cmd === 'eval') {
    const expr = args.join(' ');
    const r = await cdp(ws, 'Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true, userGesture: true });
    if (r.exceptionDetails) { console.log('EXCEPTION: ' + JSON.stringify(r.exceptionDetails.exception?.description || r.exceptionDetails)); process.exitCode = 2; }
    else console.log(typeof r.result.value === 'string' ? r.result.value : JSON.stringify(r.result.value));
  } else if (cmd === 'click') {
    const [x, y] = args.map(Number);
    for (const type of ['mousePressed', 'mouseReleased']) {
      await cdp(ws, 'Input.dispatchMouseEvent', { type, x, y, button: 'left', buttons: 1, clickCount: 1 });
    }
    console.log(`clicked ${x},${y}`);
  } else if (cmd === 'drag') {
    const [x1, y1, x2, y2] = args.slice(0, 4).map(Number);
    const steps = Number(args[4] || 12);
    await cdp(ws, 'Input.dispatchMouseEvent', { type: 'mouseMoved', x: x1, y: y1 });
    await cdp(ws, 'Input.dispatchMouseEvent', { type: 'mousePressed', x: x1, y: y1, button: 'left', buttons: 1, clickCount: 1 });
    for (let i = 1; i <= steps; i++) {
      const x = x1 + ((x2 - x1) * i) / steps, y = y1 + ((y2 - y1) * i) / steps;
      await cdp(ws, 'Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'left', buttons: 1 });
      await new Promise(r => setTimeout(r, 30));
    }
    await cdp(ws, 'Input.dispatchMouseEvent', { type: 'mouseReleased', x: x2, y: y2, button: 'left', buttons: 0, clickCount: 1 });
    console.log(`dragged ${x1},${y1} -> ${x2},${y2}`);
  } else if (cmd === 'inserttext') {
    const text = args.join(' ');
    await cdp(ws, 'Input.insertText', { text });
    console.log('inserted ' + text.length + ' chars');
  } else if (cmd === 'key') {
    const map = { Tab: ['Tab', 'Tab', 9], Enter: ['Enter', 'Enter', 13], Escape: ['Escape', 'Escape', 27], Backspace: ['Backspace', 'Backspace', 8] };
    const [k, code, vk] = map[args[0]] || [args[0], args[0], 0];
    for (const type of ['keyDown', 'keyUp']) {
      await cdp(ws, 'Input.dispatchKeyEvent', { type, key: k, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, text: k.length === 1 ? k : (k === 'Enter' ? '\r' : undefined) });
    }
    console.log('key ' + args[0]);
  } else if (cmd === 'evalnet') {
    const expr = args.join(' ');
    await cdp(ws, 'Network.enable');
    const events = [];
    ws.addEventListener('message', ev => {
      let m; try { m = JSON.parse(ev.data); } catch { return; }
      if (m.method === 'Network.requestWillBeSent' && m.params.type && m.params.type !== 'Document') {
        events.push({ id: m.params.requestId, method: m.params.request.method, url: m.params.request.url, post: (m.params.request.postData || '').slice(0, 300) });
      }
      if (m.method === 'Network.responseReceived') {
        const e = events.find(x => x.id === m.params.requestId);
        if (e) e.status = m.params.response.status;
      }
      if (m.method === 'Network.loadingFailed') {
        const e = events.find(x => x.id === m.params.requestId);
        if (e) e.failed = m.params.errorText;
      }
    });
    const r = await cdp(ws, 'Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true, userGesture: true });
    await new Promise(r2 => setTimeout(r2, 3000));
    console.log('eval:', JSON.stringify(r.result.value));
    console.log(events.map(e => `${e.method} ${e.url} -> ${e.status || e.failed || '?'} ${e.post ? '| ' + e.post.replace(/\s+/g, ' ').slice(0, 200) : ''}`).join('\n'));
  } else if (cmd === 'setcookie') {
    const [domain, name, value, flags = ''] = args;
    await cdp(ws, 'Network.setCookie', {
      name, value, domain, path: '/', secure: true, sameSite: 'Lax',
      httpOnly: flags.includes('httponly'), url: `https://${domain}/`,
    });
    console.log('cookie set: ' + name);
  } else if (cmd === 'waitdialog') {
    // waitdialog <accept|keep> <reload|noreload> [timeoutMs]
    // Учтите: Page.javascriptDialogOpening может не прийти при reload — если не сработало,
    // проверять диалог так: eval по CDP висит (таймаут) + снимок экрана; закрывать `dialog accept`
    // или клавишей (xdotool windowactivate <окно>; xdotool key Return).
    const mode = args[0] || 'keep';
    const doReload = args[1] === 'reload';
    const timeout = Number(args[2] || 30000);
    await cdp(ws, 'Page.enable');
    const p = new Promise(resolve => {
      const to = setTimeout(() => resolve(null), timeout);
      ws.addEventListener('message', ev => {
        let m; try { m = JSON.parse(ev.data); } catch { return; }
        if (m.method === 'Page.javascriptDialogOpening') { clearTimeout(to); resolve(m.params); }
      });
    });
    if (doReload) { await cdp(ws, 'Page.reload', {}); console.log('page reloaded'); }
    const d = await p;
    if (!d) { console.log('NO_DIALOG'); }
    else {
      console.log('DIALOG ' + JSON.stringify({ type: d.type, message: d.message, url: d.url }));
      if (mode === 'accept') { await cdp(ws, 'Page.handleJavaScriptDialog', { accept: true }); console.log('accepted'); }
    }
  } else if (cmd === 'dialog') {
    await cdp(ws, 'Page.enable');
    await cdp(ws, 'Page.handleJavaScriptDialog', { accept: args[0] !== 'dismiss' });
    console.log('dialog ' + (args[0] !== 'dismiss' ? 'accepted' : 'dismissed'));
  } else if (cmd === 'dl') {
    const dir = args[0];
    try {
      await cdp(ws, 'Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: dir, eventsEnabled: true });
    } catch (e) {
      await cdp(ws, 'Page.setDownloadBehavior', { behavior: 'allow', downloadPath: dir });
    }
    console.log('download dir ' + dir);
  } else if (cmd === 'shot') {
    const file = args[0] || '/tmp/shot.png';
    const r = await cdp(ws, 'Page.captureScreenshot', { format: 'png' });
    const fs = await import('node:fs');
    fs.writeFileSync(file, Buffer.from(r.data, 'base64'));
    console.log('saved ' + file);
  } else {
    console.error('unknown cmd'); process.exitCode = 1;
  }
  ws.close();
}
main().catch(e => { console.error('ERR ' + e.message); process.exit(1); });
