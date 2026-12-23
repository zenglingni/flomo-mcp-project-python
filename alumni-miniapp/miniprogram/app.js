// 小程序入口：只做全局配置与开发期登录态初始化。
// 上线时把 dev_openid 换成 wx.login → code2session，其余页面代码不变。
App({
  globalData: {
    // 后端地址：默认本机 8090；联调改端口不用改代码，控制台
    // wx.setStorageSync('api_base', 'http://127.0.0.1:8091') 后重新编译即可
    apiBase: wx.getStorageSync('api_base') || 'http://127.0.0.1:8090',
    openid: '',
    // 主题键：campus / forest / indigo / amber，样式见 app.wxss 的 .theme-*
    theme: 'campus'
  },

  onLaunch() {
    // 开发期用 storage 里的 openid 模拟登录；未设置时给一个固定值，便于反复联调同一账号
    this.globalData.openid = wx.getStorageSync('dev_openid') || 'dev-2014';
    const theme = require('./utils/theme');
    this.globalData.theme = theme.current();
    theme.apply(this.globalData.theme);
  }
});
