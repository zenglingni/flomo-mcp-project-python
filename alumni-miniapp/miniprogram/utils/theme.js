// 全站换肤：4 套预设主题，只改品牌色与页面底色（令牌见 app.wxss 的 .theme-*）。
// 持久化到 storage，重启小程序仍保留；切换时同步 tabBar 选中色。
const THEMES = [
  { key: 'campus', name: '校园红', primary: '#9e2b25', weak: '#fbeeec' },
  { key: 'forest', name: '墨绿', primary: '#1f5c3d', weak: '#e8f3ec' },
  { key: 'indigo', name: '靛蓝', primary: '#2f4a8b', weak: '#eaeefb' },
  { key: 'amber', name: '沉橙', primary: '#8a4b12', weak: '#f9f0e4' }
];

const DEFAULT_KEY = 'campus';

function find(key) {
  for (let index = 0; index < THEMES.length; index += 1) {
    if (THEMES[index].key === key) {
      return THEMES[index];
    }
  }
  return THEMES[0];
}

function current() {
  const stored = wx.getStorageSync('theme');
  return find(stored).key;
}

function currentClass() {
  return 'theme-' + current();
}

function currentName() {
  return find(current()).name;
}

// 切换并落盘；返回新的根节点 class，页面直接 setData 即可
function apply(key) {
  const theme = find(key);
  wx.setStorageSync('theme', theme.key);
  const app = getApp();
  if (app && app.globalData) {
    app.globalData.theme = theme.key;
  }
  wx.setTabBarStyle({
    color: '#8f96a3',
    selectedColor: theme.primary,
    backgroundColor: '#ffffff',
    borderStyle: 'white'
  });
  return 'theme-' + theme.key;
}

module.exports = {
  THEMES: THEMES,
  current: current,
  currentClass: currentClass,
  currentName: currentName,
  apply: apply,
  DEFAULT_KEY: DEFAULT_KEY
};
