// 小程序入口：只做全局配置与开发期登录态初始化。
// 上线时把 dev_openid 换成 wx.login → code2session，其余页面代码不变。
App({
  globalData: {
    // 后端地址：开发期指向本机；真机调试时改成同局域网电脑 IP
    apiBase: 'http://127.0.0.1:8090',
    openid: ''
  },

  onLaunch() {
    // 开发期用 storage 里的 openid 模拟登录；未设置时给一个固定值，便于反复联调同一账号
    this.globalData.openid = wx.getStorageSync('dev_openid') || 'dev-2014';
  }
});
