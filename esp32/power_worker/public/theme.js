// 最先執行：決定晝／夜（選過照選的，第一次跟系統），再載入字型（不擋畫面，載不到就用系統字）
(function () {
    var saved = null;
    try { saved = localStorage.getItem('axis-bg-mode'); } catch (e) { /* 無痕模式等：跟系統 */ }
    var day = (saved || (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark')) === 'light';
    document.documentElement.dataset.theme = day ? 'day' : 'night';
    var l = document.createElement('link');
    l.rel = 'stylesheet';
    l.href = 'https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600&family=Noto+Sans+TC:wght@400;500;700&family=Noto+Serif+TC:wght@600&display=swap';
    document.head.appendChild(l);
})();
