// P8 我的与注销：注销入口可自助找到，两种后果写清差异，确认后立即删数据。
const api = require('../../utils/api');

const STATUS_TEXT = {
  unverified: '未认证',
  pending: '审核中',
  verified: '已通过',
  rejected: '已驳回',
  deleted: '已注销'
};

Page({
  data: {
    loading: true,
    error: '',
    me: null,
    initial: '',
    statusText: '',
    badgeText: '',
    showDoc: false,
    showDelete: false,
    deleting: false,
    deleteError: ''
  },

  onShow() {
    this.load();
  },

  load() {
    this.setData({ loading: true, error: '' });
    api
      .me()
      .then((me) => {
        this.setData({
          loading: false,
          me: me,
          initial: (me.nickname || '校')[0],
          statusText: STATUS_TEXT[me.status] || me.status,
          badgeText: me.grad_year ? me.grad_year + ' 届 · ' + (me.dept || '院系未填') : '未认证'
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

  goStatus() {
    wx.navigateTo({ url: '/pages/status/index' });
  },

  onShowDoc() {
    this.setData({ showDoc: true });
  },

  onCloseDoc() {
    this.setData({ showDoc: false });
  },

  onDeleteStart() {
    this.setData({ showDelete: true, deleteError: '' });
  },

  onDeleteCancel() {
    this.setData({ showDelete: false });
  },

  onDeleteConfirm() {
    this.setData({ deleting: true, deleteError: '' });
    api
      .deleteAccount()
      .then(() => {
        this.setData({ deleting: false, showDelete: false });
        wx.showModal({
          title: '账号已注销',
          content: '你的身份信息与发帖已删除，邀请码与认证记录按合规要求保留。',
          showCancel: false,
          success: () => wx.reLaunch({ url: '/pages/auth/index' })
        });
      })
      .catch((err) => {
        this.setData({ deleting: false, deleteError: err.message });
      });
  },

  noop() {}
});
