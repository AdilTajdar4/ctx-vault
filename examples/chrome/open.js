chrome.action.onClicked.addListener(() => {
  chrome.tabs.create({url: "http://127.0.0.1:8787/stats.html"});
});
