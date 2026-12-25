global.window = {};
require("../static/dash/pages/ai_apps.js");
const [, , url, key, signIn] = process.argv;
console.log(JSON.stringify(window.aiApps(url, key, signIn === "yes")));
