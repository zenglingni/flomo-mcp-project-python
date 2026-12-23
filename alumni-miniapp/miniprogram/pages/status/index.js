// P3 认证状态：三态齐全（待审核 / 已驳回 / 已通过），驳回必须展示具体原因。
const api = require('../../utils/api');
const theme = require('../../utils/theme');

function plusHours(ts, hours) {
  if (!ts) {
    return '';
  }
  const date = new Date(ts.replace(/-/g, '/'));
  if (isNaN(date.getTime())) {
    return '';
  }
  date.setHours(date.getHours() + hours);
  const pad = (value) => (value < 10 ? '0' + value : '' + value);
  return (
    date.getFullYear() +
    '-' +
    pad(date.getMonth() + 1) +
    '-' +
    pad(date.getDate()) +
    ' ' +
    pad(date.getHours()) +
    ':' +
    pad(date.getMinutes())
  );
}

Page({
  data: {
    themeClass: theme.currentClass(),
    loading: true,
    error: '',
    me: null,
    verification: null,
    dueAt: ''
  },

  onShow() {
    this.setData({ themeClass: theme.currentClass() });
    this.load();
  },

  load() {
    this.setData({ loading: true, error: '' });
    api
      .me()
      .then((me) => {
        const verification = me.latest_verification || null;
        this.setData({
          loading: false,
          me: me,
          verification: verification,
          dueAt: verification && verification.submitted_at ? plusHours(verification.submitted_at, 24) : ''
        });
      })
      .catch((err) => {
        if (err.code === 'unauthenticated') {
          wx.reLaunch({ url: '/pages/auth/index' });
          return;
        }
        this.setData({ loading: false, error: err.message });
      });
  },

  goVerify() {
    wx.navigateTo({ url: '/pages/verify/index' });
  },

  goFeed() {
    wx.switchTab({ url: '/pages/feed/index' });
  }
});
