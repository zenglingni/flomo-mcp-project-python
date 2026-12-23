// P1 认证入口：未认证用户唯一可用页面，除「下一步」外不提供其他主按钮。
const api = require('../../utils/api');
const theme = require('../../utils/theme');

Page({
  data: {
    themeClass: theme.currentClass(),
    code: '',
    error: '',
    submitting: false,
    showDoc: false
  },

  onShow() {
    this.setData({ themeClass: theme.currentClass() });
  },

  onCodeInput(event) {
    this.setData({ code: event.detail.value, error: '' });
  },

  onNext() {
    const code = (this.data.code || '').trim();
    if (!code) {
      this.setData({ error: '请填写邀请码；没有邀请码请向任意已认证校友索取' });
      return;
    }
    this.setData({ submitting: true, error: '' });
    api
      .checkInvite(code)
      .then(() => {
        this.setData({ submitting: false });
        wx.navigateTo({ url: '/pages/verify/index?code=' + encodeURIComponent(code) });
      })
      .catch((err) => {
        this.setData({ submitting: false, error: err.message });
      });
  },

  onShowDoc() {
    this.setData({ showDoc: true });
  },

  onCloseDoc() {
    this.setData({ showDoc: false });
  },

  // 弹层内部点击不冒泡到遮罩，避免误关
  noop() {}
});
