(() => {
  "use strict";

  if (document.getElementById("wp-help-chat-root")) return;

  const translations = {
    en: {
      button: "Help",
      title: "WorkPilot Help",
      intro: "Hi! Ask me how to use WorkPilot.",
      placeholder: "Ask a WorkPilot question...",
      send: "Send",
      thinking: "Thinking...",
      error: "Sorry, I couldn't connect. Please try again.",
      disclaimer: "AI answers may occasionally be inaccurate.",
      welcome: "Hello! How can I help you with WorkPilot?"
    },
    kn: {
      button: "ಸಹಾಯ",
      title: "WorkPilot ಸಹಾಯ",
      intro: "ನಮಸ್ಕಾರ! WorkPilot ಬಳಸುವ ಬಗ್ಗೆ ಕೇಳಿ.",
      placeholder: "WorkPilot ಬಗ್ಗೆ ನಿಮ್ಮ ಪ್ರಶ್ನೆ...",
      send: "ಕಳುಹಿಸಿ",
      thinking: "ಯೋಚಿಸುತ್ತಿದೆ...",
      error: "ಸಂಪರ್ಕಿಸಲು ಸಾಧ್ಯವಾಗಲಿಲ್ಲ. ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ.",
      disclaimer: "AI ಉತ್ತರಗಳು ಕೆಲವೊಮ್ಮೆ ತಪ್ಪಾಗಿರಬಹುದು.",
      welcome: "ನಮಸ್ಕಾರ! WorkPilot ಬಗ್ಗೆ ನಿಮಗೆ ಹೇಗೆ ಸಹಾಯ ಮಾಡಲಿ?"
    },
    hi: {
      button: "सहायता",
      title: "WorkPilot सहायता",
      intro: "नमस्ते! WorkPilot इस्तेमाल करने के बारे में पूछें।",
      placeholder: "WorkPilot के बारे में पूछें...",
      send: "भेजें",
      thinking: "सोच रहा है...",
      error: "कनेक्ट नहीं हो पाया। कृपया फिर कोशिश करें।",
      disclaimer: "AI के जवाब कभी-कभी गलत हो सकते हैं।",
      welcome: "नमस्ते! WorkPilot में मैं आपकी कैसे मदद कर सकता हूँ?"
    }
  };

  let language = (localStorage.getItem("workpilot_language") || "en").toLowerCase();
  if (!translations[language]) language = "en";
  let history = [];
  let busy = false;

  const root = document.createElement("div");
  root.id = "wp-help-chat-root";
  root.innerHTML = `
    <style>
      #wp-help-chat-root{font-family:inherit;position:fixed;right:22px;bottom:22px;z-index:99999;color:#202938}
      #wp-help-chat-root *{box-sizing:border-box}
      #wp-help-chat-toggle{border:0;border-radius:999px;padding:13px 20px;background:#315fce;color:white;font-size:15px;font-weight:600;box-shadow:0 5px 22px #0002;cursor:pointer}
      #wp-help-chat-panel{display:none;position:absolute;right:0;bottom:60px;width:min(365px,calc(100vw - 28px));height:min(510px,calc(100vh - 110px));background:#fff;border:1px solid #dce3ee;border-radius:16px;box-shadow:0 12px 40px #0002;overflow:hidden;flex-direction:column}
      #wp-help-chat-panel.wp-open{display:flex}
      #wp-help-chat-header{background:#315fce;color:white;padding:14px 16px;display:flex;align-items:center;justify-content:space-between}
      #wp-help-chat-header strong{font-size:15px}
      #wp-help-chat-close{background:transparent;border:0;color:white;font-size:23px;cursor:pointer;line-height:1}
      #wp-help-chat-intro{padding:10px 14px;background:#f5f7fb;color:#536174;font-size:12px}
      #wp-help-chat-messages{flex:1;overflow-y:auto;padding:13px;display:flex;flex-direction:column;gap:10px}
      .wp-help-bubble{max-width:88%;padding:10px 12px;border-radius:13px;font-size:13px;line-height:1.5;white-space:pre-wrap;overflow-wrap:anywhere}
      .wp-help-bubble.wp-user{align-self:flex-end;background:#e9efff;color:#20345e}
      .wp-help-bubble.wp-assistant{align-self:flex-start;background:#f0f2f6;color:#263244}
      #wp-help-chat-form{display:flex;gap:7px;padding:11px;border-top:1px solid #e5e9f0}
      #wp-help-chat-input{min-width:0;flex:1;border:1px solid #ccd5e2;border-radius:9px;padding:10px;font:inherit;font-size:13px;outline:none}
      #wp-help-chat-input:focus{border-color:#315fce}
      #wp-help-chat-send{border:0;border-radius:9px;background:#315fce;color:white;padding:0 13px;cursor:pointer;font-size:13px}
      #wp-help-chat-send:disabled{opacity:.55;cursor:wait}
      #wp-help-chat-note{text-align:center;color:#8993a2;font-size:10px;padding:0 8px 9px}
      @media(max-width:480px){#wp-help-chat-root{right:14px;bottom:14px}#wp-help-chat-panel{right:0}}
    </style>
    <section id="wp-help-chat-panel" aria-label="WorkPilot Help Chat">
      <header id="wp-help-chat-header">
        <strong id="wp-help-chat-title">WorkPilot Help</strong>
        <button id="wp-help-chat-close" type="button" aria-label="Close">×</button>
      </header>
      <div id="wp-help-chat-intro"></div>
      <div id="wp-help-chat-messages" aria-live="polite"></div>
      <form id="wp-help-chat-form">
        <input id="wp-help-chat-input" maxlength="1200" autocomplete="off">
        <button id="wp-help-chat-send" type="submit"></button>
      </form>
      <div id="wp-help-chat-note"></div>
    </section>
    <button id="wp-help-chat-toggle" type="button"></button>
  `;

  document.body.appendChild(root);

  const panel = root.querySelector("#wp-help-chat-panel");
  const toggle = root.querySelector("#wp-help-chat-toggle");
  const close = root.querySelector("#wp-help-chat-close");
  const title = root.querySelector("#wp-help-chat-title");
  const intro = root.querySelector("#wp-help-chat-intro");
  const messages = root.querySelector("#wp-help-chat-messages");
  const form = root.querySelector("#wp-help-chat-form");
  const input = root.querySelector("#wp-help-chat-input");
  const send = root.querySelector("#wp-help-chat-send");
  const note = root.querySelector("#wp-help-chat-note");

  function applyLanguage() {
    const t = translations[language] || translations.en;
    toggle.textContent = "✦ " + t.button;
    title.textContent = t.title;
    intro.textContent = t.intro;
    input.placeholder = t.placeholder;
    send.textContent = t.send;
    note.textContent = t.disclaimer;
  }

  function addBubble(text, role) {
    const bubble = document.createElement("div");
    bubble.className = "wp-help-bubble " + (role === "user" ? "wp-user" : "wp-assistant");
    bubble.textContent = text;
    messages.appendChild(bubble);
    messages.scrollTop = messages.scrollHeight;
    return bubble;
  }

  function openPanel() {
    panel.classList.add("wp-open");
    toggle.style.display = "none";
    if (!messages.childElementCount) addBubble(translations[language].welcome, "assistant");
    input.focus();
  }

  function closePanel() {
    panel.classList.remove("wp-open");
    toggle.style.display = "";
  }

  toggle.addEventListener("click", openPanel);
  close.addEventListener("click", closePanel);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const message = input.value.trim();
    if (!message || busy) return;

    busy = true;
    input.value = "";
    addBubble(message, "user");
    const waiting = addBubble(translations[language].thinking, "assistant");
    send.disabled = true;

    try {
      const response = await fetch("/api/v1/help/chat", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...((location.pathname.startsWith("/customer")
            ? localStorage.getItem("workpilot_customer_token")
            : sessionStorage.getItem("workpilot_token"))
            ? {
                "Authorization": "Bearer " + (
                  location.pathname.startsWith("/customer")
                    ? localStorage.getItem("workpilot_customer_token")
                    : sessionStorage.getItem("workpilot_token")
                )
              }
            : {})
        },
        body: JSON.stringify({
          message,
          history: history.slice(-8),
          language
        })
      });

      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.answer) throw new Error("Chat request failed");

      waiting.textContent = data.answer;
      history.push({role: "user", content: message});
      history.push({role: "assistant", content: data.answer});
      history = history.slice(-8);
    } catch (_) {
      waiting.textContent = translations[language].error;
    } finally {
      busy = false;
      send.disabled = false;
      input.focus();
      messages.scrollTop = messages.scrollHeight;
    }
  });

  window.addEventListener("storage", (event) => {
    if (event.key === "workpilot_language") {
      language = (event.newValue || "en").toLowerCase();
      if (!translations[language]) language = "en";
      applyLanguage();
    }
  });

  applyLanguage();
})();
