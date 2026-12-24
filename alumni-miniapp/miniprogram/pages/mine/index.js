// P8 我的与注销：注销入口可自助找到，两种后果写清差异，确认后立即删数据。
const api = require('../../utils/api');
const theme = require('../../utils/theme');

const STATUS_TEXT = {
  unverified: '未认证',
  pending: '审核中',
  verified: '已通过',
  rejected: '已驳回',
  deleted: '已注销'
};

Page({
  data: {
    themeClass: theme.currentClass(),
    themeList: theme.THEMES,
    themeName: theme.currentName(),
    showTheme: false,
    loading: true,
    error: '',
    me: null,
    initial: '',
    avatarUrl: '',
    statusText: '',
    badgeText: '',
    avatarBusy: false,
    showNickname: false,
    nicknameDraft: '',
    nicknameError: '',
    showDoc: false,
    showDelete: false,
    deleting: false,
    deleteError: ''
  },

  onShow() {
    this.setData({
      themeClass: theme.currentClass(),
      themeName: theme.currentName()
    });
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
          avatarUrl: api.mediaUrl(me.avatar),
          nicknameDraft: me.nickname,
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

  // ------------------------------------------------------------------ 换肤

  onThemeOpen() {
    this.setData({ showTheme: true });
  },

  onThemeClose() {
    this.setData({ showTheme: false });
  },

  onThemePick(event) {
    const key = event.currentTarget.dataset.key;
    const themeClass = theme.apply(key);
    this.setData({ themeClass: themeClass, themeName: theme.currentName(), showTheme: false });
  },

  goStatus() {
    wx.navigateTo({ url: '/pages/status/index' });
  },

  // 我的收藏：独立的列表页入口，展示本人收藏的全部内容
  goFavorites() {
    wx.navigateTo({ url: '/pages/favorites/index' });
  },

  // ------------------------------------------------------------------ 头像

  onAvatarTap() {
    if (this.data.avatarBusy) {
      return;
    }
    wx.chooseMedia({
      count: 1,
      mediaType: ['image'],
      sourceType: ['album', 'camera'],
      success: (res) => {
        const file = res.tempFiles[0];
        if (file.size > 5 * 1024 * 1024) {
          // 超过 5MB 先压缩；压缩失败再提示换图
          wx.compressImage({
            src: file.tempFilePath,
            quality: 60,
            success: (out) => this.uploadAvatar(out.tempFilePath),
            fail: () => wx.showToast({ title: '图片超过 5MB 且压缩失败，请换一张', icon: 'none' })
          });
          return;
        }
        this.uploadAvatar(file.tempFilePath);
      }
    });
  },

  uploadAvatar(filePath) {
    this.setData({ avatarBusy: true });
    api
      .uploadAvatar(filePath)
      .then((data) => {
        this.setData({ avatarBusy: false, avatarUrl: api.mediaUrl(data.avatar), 'me.avatar': data.avatar });
      })
      .catch((err) => {
        this.setData({ avatarBusy: false });
        wx.showModal({ title: '头像上传失败', content: err.message, showCancel: false });
      });
  },

  // ------------------------------------------------------------------ 昵称

  onNicknameTap() {
    this.setData({
      showNickname: true,
      nicknameDraft: (this.data.me && this.data.me.nickname) || '',
      nicknameError: ''
    });
  },

  onNicknameInput(event) {
    this.setData({ nicknameDraft: event.detail.value, nicknameError: '' });
  },

  onNicknameCancel() {
    this.setData({ showNickname: false, nicknameError: '' });
  },

  onNicknameSave() {
    const nickname = (this.data.nicknameDraft || '').trim();
    if (!nickname) {
      this.setData({ nicknameError: '昵称不能为空，请填写 1–20 个字' });
      return;
    }
    if (nickname.length > 20) {
      this.setData({ nicknameError: '昵称最多 20 个字，当前 ' + nickname.length + ' 个字' });
      return;
    }
    api
      .updateProfile(nickname)
      .then((data) => {
        this.setData({
          showNickname: false,
          'me.nickname': data.nickname,
          initial: (data.nickname || '校')[0]
        });
        wx.showToast({ title: '昵称已更新', icon: 'none' });
      })
      .catch((err) => this.setData({ nicknameError: err.message }));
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
