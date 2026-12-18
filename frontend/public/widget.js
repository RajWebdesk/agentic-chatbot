/*
 * Chat widget (Phase 8, tasks 8.1 to 8.4; decision D-083).
 *
 * Install on any website with ONE tag (the dashboard will show it with the real values):
 *
 *   <script src="https://YOUR-FRONTEND/widget.js" data-widget-id="wid_..." data-api-url="https://YOUR-API" defer></script>
 *
 * Optional: data-title="Assistant", data-color="#1a56db", data-greeting="Hi! ..."
 *
 * Plain JavaScript with no libraries, so it needs no build step and nothing to download. It draws inside a Shadow DOM, so
 * the host page's styles cannot break it and it cannot break the page. It holds no secret: the widget id is public, and the
 * backend decides the project from it and from the website's address (POST /api/session, D-073). Everything the assistant
 * writes is drawn as text nodes, never as HTML.
 */
(function () {
  "use strict";

  var script = document.currentScript;
  if (!script || window.__webdeskWidgetStarted) return;
  window.__webdeskWidgetStarted = true;

  var WIDGET_ID = (script.getAttribute("data-widget-id") || "").trim();
  var TITLE = (script.getAttribute("data-title") || "Assistant").slice(0, 40);
  var GREETING = (script.getAttribute("data-greeting") || "Hi! Ask me about our products, prices and stock.").slice(0, 300);
  var COLOR = /^#[0-9a-fA-F]{6}$/.test(script.getAttribute("data-color") || "") ? script.getAttribute("data-color") : "#1a56db";
  var API_URL = (script.getAttribute("data-api-url") || "").trim().replace(/\/+$/, "");
  if (!API_URL) {
    try {
      API_URL = new URL(script.src).origin;
    } catch (e) {
      API_URL = "";
    }
  }
  var MAX_CHARS = 2000; // the backend is the real limit
  var TIMEOUT_MS = 70000; // the backend may wait about 30 s for the AI, plus one retry

  if (!WIDGET_ID || !API_URL) {
    if (window.console) console.warn("[chat widget] data-widget-id (and a reachable api url) are required.");
    return;
  }

  // ---------------------------------------------------------------- storage (may be blocked: fall back to memory)
  var memory = {};
  var SESSION_KEY = "webdesk.chat." + WIDGET_ID + ".session";
  var CONVERSATION_KEY = "webdesk.chat." + WIDGET_ID + ".conversation"; // only an id, not a secret; the messages stay on the server
  function load(key) {
    try {
      return window.localStorage.getItem(key);
    } catch (e) {
      return memory[key] || null;
    }
  }
  function save(key, value) {
    try {
      if (value === null) window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, value);
    } catch (e) {
      memory[key] = value;
    }
  }

  // ---------------------------------------------------------------- talking to the backend
  function ApiError(message, status, retryAfter) {
    this.message = message;
    this.status = status;
    this.retryAfter = retryAfter || 0; // seconds the server asked us to wait (429)
  }

  function request(path, init) {
    var controller = typeof AbortController === "function" ? new AbortController() : null;
    var timer = controller ? setTimeout(function () { controller.abort(); }, TIMEOUT_MS) : null;
    var options = { method: init.method, headers: init.headers, body: init.body, cache: "no-store", credentials: "omit" };
    if (controller) options.signal = controller.signal;
    return fetch(API_URL + path, options)
      .then(
        function (response) {
          return response.json().then(
            function (body) { return { response: response, body: body }; },
            function () { return { response: response, body: null }; }
          );
        },
        function () {
          throw new ApiError("Could not reach the server. Check your connection and try again.", null);
        }
      )
      .then(function (result) {
        if (result.response.ok) return result.body;
        var detail = result.body && typeof result.body.detail === "string" ? result.body.detail : null;
        if (result.response.status === 422) throw new ApiError("Your message could not be sent. Please check it and try again.", 422);
        var wait = parseInt(result.response.headers.get("Retry-After") || "0", 10);
        throw new ApiError(detail || "Something went wrong. Please try again.", result.response.status, wait > 0 ? wait : 0);
      })
      .then(
        function (value) { if (timer) clearTimeout(timer); return value; },
        function (error) { if (timer) clearTimeout(timer); throw error; }
      );
  }

  // Several calls may need a session at once: they share one request.
  var sessionRequest = null;
  function ensureSession() {
    var saved = load(SESSION_KEY);
    if (saved) return Promise.resolve(saved);
    if (!sessionRequest) {
      sessionRequest = request("/api/session", { method: "POST", headers: { "X-Widget-Id": WIDGET_ID } })
        .then(function (created) {
          save(SESSION_KEY, created.session_token);
          return created.session_token;
        })
        .then(
          function (token) { sessionRequest = null; return token; },
          function (error) {
            sessionRequest = null;
            if (error.status === 403) throw new ApiError("The chat is not available on this website.", 403);
            throw error;
          }
        );
    }
    return sessionRequest;
  }

  // A chat call with the session token. If the session has ended (401) a new one is started and the call tried once more.
  function withSession(path, init, attempt) {
    return ensureSession().then(function (token) {
      var headers = { "X-Session-Token": token };
      for (var name in init.headers || {}) headers[name] = init.headers[name];
      return request(path, { method: init.method, headers: headers, body: init.body }).catch(function (error) {
        if (error.status === 401 && !attempt) {
          save(SESSION_KEY, null);
          return withSession(path, init, 1);
        }
        throw error;
      });
    });
  }

  function sendMessage(text, conversationId) {
    var body = { message: text };
    if (conversationId) body.conversation_id = conversationId;
    return withSession("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }

  // The Confirm and Cancel buttons. Only a click here (a real browser event, with this visitor's session token) can send a
  // proposed action; typing "yes" in the chat does nothing.
  function decideAction(actionId, decision) {
    return withSession("/api/actions/" + encodeURIComponent(actionId) + "/" + decision, { method: "POST", headers: {}, body: "" });
  }

  function getHistory(conversationId) {
    return withSession("/api/conversations/" + encodeURIComponent(conversationId) + "/messages", { method: "GET", headers: {} });
  }

  // ---------------------------------------------------------------- drawing an answer safely (links, bold, bullets only)
  var TOKEN_SOURCE = /\[([^\]\n]{1,200})\]\((https?:\/\/[^\s)]{1,2000})\)|\*\*([^*\n]{1,200})\*\*|(https?:\/\/[^\s<>()[\]]{1,2000})/.source;

  function isWebUrl(value) {
    try {
      var url = new URL(value);
      return url.protocol === "http:" || url.protocol === "https:";
    } catch (e) {
      return false;
    }
  }

  function link(label, href) {
    var a = document.createElement("a");
    a.textContent = label;
    a.href = href;
    a.target = "_blank";
    a.rel = "noopener noreferrer nofollow";
    return a;
  }

  function appendRich(parent, input) {
    var text = input.replace(/^[ \t]*[*-][ \t]+/gm, "• ");
    var cursor = 0;
    var match;
    // A fresh pattern for every call: the bold branch calls this function again, and a shared pattern would lose its place.
    var TOKEN = new RegExp(TOKEN_SOURCE, "g");
    while ((match = TOKEN.exec(text)) !== null) {
      if (match.index > cursor) parent.appendChild(document.createTextNode(text.slice(cursor, match.index)));
      cursor = match.index + match[0].length;
      if (match[1] !== undefined) {
        parent.appendChild(isWebUrl(match[2]) ? link(match[1], match[2]) : document.createTextNode(match[0]));
      } else if (match[3] !== undefined) {
        var strong = document.createElement("strong");
        appendRich(strong, match[3]);
        parent.appendChild(strong);
      } else {
        var bare = match[4];
        var trailing = (/[.,;:!?]+$/.exec(bare) || [""])[0];
        var address = trailing ? bare.slice(0, -trailing.length) : bare;
        if (isWebUrl(address)) {
          parent.appendChild(link(address, address));
          if (trailing) parent.appendChild(document.createTextNode(trailing));
        } else {
          parent.appendChild(document.createTextNode(match[0]));
        }
      }
    }
    if (cursor < text.length) parent.appendChild(document.createTextNode(text.slice(cursor)));
  }

  // ---------------------------------------------------------------- the interface
  var CSS =
    ":host{all:initial}" +
    "*{box-sizing:border-box;font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}" +
    ".launcher{position:fixed;right:20px;bottom:20px;width:56px;height:56px;border-radius:50%;border:0;background:" + COLOR + ";color:#fff;cursor:pointer;box-shadow:0 4px 14px rgba(0,0,0,.3);display:flex;align-items:center;justify-content:center;z-index:2147483000}" +
    ".launcher:focus-visible,.send:focus-visible,.close:focus-visible,textarea:focus-visible,.retry:focus-visible{outline:3px solid #f5a524;outline-offset:2px}" +
    ".retry:disabled{opacity:.5;cursor:not-allowed}" +
    ".launcher svg{width:26px;height:26px;fill:currentColor}" +
    ".panel{position:fixed;right:20px;bottom:88px;width:380px;max-width:calc(100vw - 40px);height:560px;max-height:calc(100vh - 110px);background:#fff;color:#1f2933;border-radius:14px;box-shadow:0 10px 40px rgba(0,0,0,.28);display:none;flex-direction:column;overflow:hidden;z-index:2147483000}" +
    ".panel.open{display:flex;animation:rise .18s ease-out}" +
    "@keyframes rise{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}" +
    "@media (prefers-reduced-motion:reduce){.panel.open{animation:none}}" +
    ".head{display:flex;align-items:center;justify-content:space-between;padding:12px 14px;background:" + COLOR + ";color:#fff}" +
    ".title{font-size:16px;font-weight:600;margin:0}" +
    ".actions{display:flex;gap:4px;align-items:center}" +
    ".again{background:transparent;border:1px solid rgba(255,255,255,.6);color:#fff;font-size:12px;cursor:pointer;padding:3px 8px;border-radius:6px}" +
    ".again:disabled{opacity:.5;cursor:not-allowed}" +
    ".again:focus-visible{outline:3px solid #f5a524;outline-offset:2px}" +
    ".close{background:transparent;border:0;color:#fff;font-size:22px;line-height:1;cursor:pointer;padding:4px 8px;border-radius:6px}" +
    ".log{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:8px;background:#f5f7fa}" +
    ".msg{max-width:85%;padding:9px 12px;border-radius:12px;font-size:14px;line-height:1.45;white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere}" +
    ".msg.user{align-self:flex-end;background:" + COLOR + ";color:#fff;border-bottom-right-radius:4px}" +
    ".msg.bot{align-self:flex-start;background:#fff;border:1px solid #dde3ea;border-bottom-left-radius:4px}" +
    ".msg.user.failed{opacity:.6}" +
    ".msg a{color:inherit;text-decoration:underline}" +
    ".msg.bot a{color:" + COLOR + "}" +
    ".cards{align-self:flex-start;list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:6px;max-width:90%}" +
    ".card{display:flex;gap:10px;background:#fff;border:1px solid #dde3ea;border-radius:10px;padding:8px;font-size:13px;align-items:center}" +
    ".card img{width:56px;height:56px;object-fit:cover;border-radius:6px;flex:none;background:#eef1f5}" +
    ".card .name{font-weight:600;color:" + COLOR + ";text-decoration:none;overflow-wrap:anywhere}" +
    ".card a.name:hover{text-decoration:underline}" +
    ".card .price{display:block;color:#1f2933}" +
    ".card .stock{display:block;font-size:12px}.card .in{color:#1b7f3b}.card .out{color:#b42318}" +
    ".action{align-self:flex-start;max-width:90%;background:#fff;border:1px solid " + COLOR + ";border-radius:10px;padding:10px 12px;font-size:13px}" +
    ".action .what{margin:0 0 8px;overflow-wrap:anywhere}" +
    ".action button{border-radius:6px;padding:6px 12px;font-size:13px;cursor:pointer;margin-right:6px}" +
    ".action .yes{background:" + COLOR + ";color:#fff;border:1px solid " + COLOR + "}" +
    ".action .no{background:#fff;color:#1f2933;border:1px solid #bcc5d0}" +
    ".action button:disabled{opacity:.5;cursor:not-allowed}" +
    ".action button:focus-visible{outline:3px solid #f5a524;outline-offset:2px}" +
    ".status{align-self:flex-start;font-size:13px;color:#52606d;padding:2px 4px}" +
    ".error{align-self:stretch;background:#fdecea;border:1px solid #f5b5ae;color:#8a1c12;border-radius:10px;padding:9px 12px;font-size:13px}" +
    ".retry{margin-top:6px;border:1px solid #8a1c12;background:#fff;color:#8a1c12;border-radius:6px;padding:4px 10px;cursor:pointer;font-size:13px}" +
    "form{display:flex;gap:8px;padding:10px;border-top:1px solid #dde3ea;background:#fff;align-items:flex-end}" +
    "textarea{flex:1;resize:none;border:1px solid #bcc5d0;border-radius:8px;padding:8px 10px;font-size:14px;line-height:1.4;max-height:96px;color:#1f2933;background:#fff}" +
    ".send{border:0;border-radius:8px;background:" + COLOR + ";color:#fff;padding:9px 14px;font-size:14px;cursor:pointer}" +
    ".send:disabled{opacity:.5;cursor:not-allowed}" +
    ".sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}" +
    "@media (max-width:480px){.panel{right:0;bottom:0;left:0;top:0;width:100%;max-width:none;height:100%;max-height:none;border-radius:0}.launcher{right:14px;bottom:14px}.panel.open~.launcher{display:none}textarea{font-size:16px}}";

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function start() {
    var host = document.createElement("div");
    host.setAttribute("data-webdesk-chat", "");
    var root = host.attachShadow({ mode: "open" });
    var style = document.createElement("style");
    style.textContent = CSS;
    root.appendChild(style);

    var launcher = el("button", "launcher");
    launcher.type = "button";
    launcher.setAttribute("aria-label", "Open chat");
    launcher.setAttribute("aria-expanded", "false");
    launcher.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 3h16a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/></svg>';

    var panel = el("div", "panel");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", TITLE);
    var head = el("div", "head");
    head.appendChild(el("h2", "title", TITLE));
    var actions = el("div", "actions");
    var again = el("button", "again", "New chat");
    again.type = "button";
    again.setAttribute("aria-label", "Start a new conversation");
    var close = el("button", "close", "×");
    close.type = "button";
    close.setAttribute("aria-label", "Close chat");
    actions.appendChild(again);
    actions.appendChild(close);
    head.appendChild(actions);

    var log = el("div", "log");
    log.setAttribute("role", "log");
    log.setAttribute("aria-live", "polite");
    log.setAttribute("aria-label", "Conversation");

    var form = el("form");
    var label = el("label", "sr", "Your message");
    label.setAttribute("for", "msg");
    var input = el("textarea");
    input.id = "msg";
    input.rows = 1;
    input.maxLength = MAX_CHARS;
    input.placeholder = "Type your message…";
    var send = el("button", "send", "Send");
    send.type = "submit";
    form.appendChild(label);
    form.appendChild(input);
    form.appendChild(send);

    panel.appendChild(head);
    panel.appendChild(log);
    panel.appendChild(form);
    root.appendChild(panel);
    root.appendChild(launcher);
    document.body.appendChild(host);

    var conversationId = null;
    var busy = false;
    var greeted = false;

    function scroll() { log.scrollTop = log.scrollHeight; }
    function bubble(kind, text, rich) {
      var node = el("div", "msg " + kind);
      if (rich) appendRich(node, text);
      else node.textContent = text;
      log.appendChild(node);
      scroll();
      return node;
    }

    function setBusy(value) {
      busy = value;
      send.disabled = value;
      input.disabled = value;
      again.disabled = value;
    }

    // The products the assistant named: price, stock and link come from the store, not from the AI's words.
    function cards(products) {
      var list = el("ul", "cards");
      list.setAttribute("aria-label", "Products mentioned in the answer");
      products.forEach(function (product) {
        if (!product || typeof product.title !== "string") return;
        var item = el("li", "card");
        if (typeof product.image_url === "string" && /^https:\/\//i.test(product.image_url)) {
          var image = document.createElement("img");
          image.src = product.image_url;
          image.alt = "";
          image.loading = "lazy";
          image.referrerPolicy = "no-referrer";
          item.appendChild(image);
        }
        var body = el("div");
        body.appendChild(typeof product.url === "string" && isWebUrl(product.url) ? link(product.title, product.url) : el("span", "", product.title));
        body.firstChild.className = "name";
        if (product.price_display) body.appendChild(el("span", "price", String(product.price_display)));
        body.appendChild(el("span", product.in_stock ? "stock in" : "stock out", product.in_stock ? "In stock" : "Out of stock"));
        item.appendChild(body);
        list.appendChild(item);
      });
      if (list.children.length) {
        log.appendChild(list);
        scroll();
      }
    }

    var UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

    // A proposed action waiting for the customer: what will be sent is the store's record, not the AI's wording.
    function actionBox(action) {
      if (!action || typeof action.summary !== "string" || typeof action.id !== "string" || !UUID.test(action.id)) return;
      var box = el("div", "action");
      box.setAttribute("role", "group");
      box.setAttribute("aria-label", "Confirm or cancel this request");
      box.appendChild(el("p", "what", action.summary));
      var yes = el("button", "yes", "Confirm and send");
      var no = el("button", "no", "Cancel");
      yes.type = no.type = "button";
      function decide(decision) {
        yes.disabled = no.disabled = true;
        decideAction(action.id, decision).then(
          function (result) {
            box.remove();
            bubble("bot", result && typeof result.message === "string" ? result.message : "Done.", false);
          },
          function (error) {
            if (error && error.status === 404) { box.remove(); bubble("bot", "That request is no longer available.", false); return; }
            yes.disabled = no.disabled = false;
            var note = box.querySelector(".err") || box.appendChild(el("p", "what err"));
            note.textContent = "That did not go through. Please try again.";
          }
        );
      }
      yes.addEventListener("click", function () { decide("confirm"); });
      no.addEventListener("click", function () { decide("cancel"); });
      box.appendChild(yes);
      box.appendChild(no);
      log.appendChild(box);
      scroll();
    }

    function assistantMessage(message) {
      bubble("bot", message.content, true);
      if (message.reply && message.reply.products && message.reply.products.length) cards(message.reply.products);
      if (message.reply && message.reply.actions) message.reply.actions.slice(0, 3).forEach(actionBox);
    }

    function forgetConversation() {
      conversationId = null;
      save(CONVERSATION_KEY, null);
    }

    // Reopen the earlier conversation (once, the first time the panel opens after a page load).
    function restore() {
      var saved = load(CONVERSATION_KEY);
      if (!saved) return Promise.resolve(false);
      setBusy(true);
      var note = el("div", "status", "Loading your conversation…");
      log.appendChild(note);
      return getHistory(saved).then(
        function (history) {
          note.remove();
          conversationId = saved;
          history.messages.forEach(function (message) {
            if (message.role === "user") bubble("user", message.content, false);
            else assistantMessage(message);
          });
          setBusy(false);
          return history.messages.length > 0;
        },
        function (error) {
          note.remove();
          if (error.status === 404 || error.status === 422 || error.status === 401) forgetConversation(); // it no longer exists
          else log.appendChild(el("div", "error", "We could not load your previous conversation."));
          setBusy(false);
          return false;
        }
      );
    }

    function deliver(text, userNode) {
      setBusy(true);
      var typing = el("div", "status", "Assistant is typing…");
      typing.setAttribute("role", "status");
      log.appendChild(typing);
      scroll();
      sendMessage(text, conversationId).then(
        function (result) {
          typing.remove();
          conversationId = result.conversation_id;
          save(CONVERSATION_KEY, conversationId);
          userNode.classList.remove("failed");
          assistantMessage(result.assistant_message);
          setBusy(false);
          input.focus();
        },
        function (error) {
          typing.remove();
          userNode.classList.add("failed");
          if (error.status === 404 && conversationId) forgetConversation(); // that conversation is gone: the retry starts a new one
          var box = el("div", "error");
          box.setAttribute("role", "alert");
          box.appendChild(el("div", "", error.message || "Something went wrong. Please try again."));
          if (error.status !== 403) {
            var retry = el("button", "retry", "Retry");
            retry.type = "button";
            retry.addEventListener("click", function () {
              box.remove();
              deliver(text, userNode);
            });
            box.appendChild(retry);
            if (error.status === 429 && error.retryAfter) {
              // Asked to slow down: Retry waits (at most a minute; a longer limit says so in the message above).
              var left = Math.min(error.retryAfter, 60);
              retry.disabled = true;
              var tick = setInterval(function () {
                left -= 1;
                if (left <= 0 || !box.isConnected) {
                  clearInterval(tick);
                  retry.disabled = false;
                  retry.textContent = "Retry";
                } else {
                  retry.textContent = "Retry in " + left + " s";
                }
              }, 1000);
              retry.textContent = "Retry in " + left + " s";
            }
          }
          log.appendChild(box);
          scroll();
          setBusy(false);
        }
      );
    }

    function openPanel() {
      panel.classList.add("open");
      launcher.setAttribute("aria-expanded", "true");
      launcher.setAttribute("aria-label", "Close chat");
      if (!greeted) {
        greeted = true;
        restore().then(function (hadHistory) {
          if (!hadHistory && !log.children.length) bubble("bot", GREETING, false);
          input.focus();
        });
      }
      input.focus();
    }
    function closePanel() {
      panel.classList.remove("open");
      launcher.setAttribute("aria-expanded", "false");
      launcher.setAttribute("aria-label", "Open chat");
      launcher.focus();
    }
    function toggle() {
      if (panel.classList.contains("open")) closePanel();
      else openPanel();
    }

    launcher.addEventListener("click", toggle);
    close.addEventListener("click", closePanel);
    again.addEventListener("click", function () {
      if (busy) return;
      forgetConversation();
      log.textContent = "";
      bubble("bot", GREETING, false);
      input.focus();
    });
    panel.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        event.stopPropagation();
        closePanel();
      }
    });

    function submit() {
      var text = input.value.trim();
      if (!text || busy) return;
      input.value = "";
      input.style.height = "";
      deliver(text, bubble("user", text, false));
    }
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      submit();
    });
    input.addEventListener("keydown", function (event) {
      // Enter sends, Shift+Enter adds a line; Enter while composing text (IME) does nothing.
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        submit();
      }
    });
    input.addEventListener("input", function () {
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight, 96) + "px";
    });

    window.WebDeskChat = { open: openPanel, close: closePanel };
  }

  if (document.body) start();
  else document.addEventListener("DOMContentLoaded", start);
})();
