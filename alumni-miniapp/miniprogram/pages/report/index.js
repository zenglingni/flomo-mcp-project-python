// P7 举报与拉黑：三级举报必须带级别；拉黑对信息流立即生效，可原路解除。
const api = require('../../utils/api');
const theme = require('../../utils/theme');

const LEVELS = [
  { value: 'spam', label: '垃圾广告或引流' },
  { value: 'abuse', label: '人身攻击或骚扰' },
  { value: 'privacy', label: '泄露他人隐私' }
];

Page({
  data: {
    themeClass: theme.currentClass(),
    levels: LEVELS,
    level: 'spam',
    targetType: 'post',
    targetId: 0,
    authorId: 0,
    note: '',
    error: '',
    submitting: false,
    submitted: false,
    blocked: false,
    blockBusy: false,
    blockError: ''
  },

  onLoad(options) {
    this.setData({
      themeClass: theme.currentClass(),
      targetType: options.target_type || 'post',
      targetId: Number(options.target_id || 0),
      authorId: Number(options.author_id || 0)
    });
  },

  onPickLevel(event) {
    this.setData({ level: event.currentTarget.dataset.level, error: '' });
  },

  onNoteInput(event) {
    this.setData({ note: event.detail.value });
  },

  onSubmit() {
    if (!this.data.targetId) {
      this.setData({ error: '举报对象缺失，请返回列表重新进入' });
      return;
    }
    this.setData({ submitting: true, error: '' });
    api
      .report({
        target_type: this.data.targetType,
        target_id: this.data.targetId,
        level: this.data.level,
        note: (this.data.note || '').trim()
      })
      .then(() => this.setData({ submitting: false, submitted: true }))
      .catch((err) => {
        this.setData({ submitting: false, error: err.message });
      });
  },

  onToggleBlock() {
    if (!this.data.authorId) {
      this.setData({ blockError: '缺少被拉黑的用户，请返回列表重新进入' });
      return;
    }
    this.setData({ blockBusy: true, blockError: '' });
    api
      .toggleBlock(this.data.authorId)
      .then((data) => this.setData({ blockBusy: false, blocked: data.blocked }))
      .catch((err) => this.setData({ blockBusy: false, blockError: err.message }));
  },

  onBack() {
    wx.navigateBack();
  }
});
