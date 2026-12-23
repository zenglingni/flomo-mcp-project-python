// P5 发帖：机审拦截保留草稿、待审状态提前告知，未认证时按钮禁用并说明原因。
const api = require('../../utils/api');
const theme = require('../../utils/theme');

const MAX_BODY = 1000;

Page({
  data: {
    themeClass: theme.currentClass(),
    me: null,
    meLoading: true,
    body: '',
    count: 0,
    isJob: false,
    company: '',
    title: '',
    city: '',
    years: '',
    errors: {},
    notice: '',
    submitting: false,
    posted: null
  },

  onShow() {
    this.setData({ meLoading: true, themeClass: theme.currentClass() });
    api
      .me()
      .then((me) => this.setData({ me: me, meLoading: false }))
      .catch((err) => {
        this.setData({ meLoading: false });
        if (err.code === 'unauthenticated') {
          wx.reLaunch({ url: '/pages/auth/index' });
        }
      });
  },

  onBodyInput(event) {
    const body = event.detail.value;
    this.setData({ body: body, count: body.length, 'errors.body': '' });
  },

  onToggleJob(event) {
    const isJob = event.detail.value;
    this.setData({ isJob: isJob, errors: {} });
  },

  onInput(event) {
    const key = event.currentTarget.dataset.key;
    const patch = { notice: '' };
    patch[key] = event.detail.value;
    patch['errors.' + key] = '';
    this.setData(patch);
  },

  onSubmit() {
    if (!this.data.me || this.data.me.status !== 'verified') {
      return;
    }
    const errors = {};
    const body = (this.data.body || '').trim();
    if (!body) {
      errors.body = '请写点内容再发布';
    } else if (body.length > MAX_BODY) {
      errors.body = '正文最多 ' + MAX_BODY + ' 字，当前 ' + body.length + ' 字';
    }
    if (this.data.isJob) {
      ['company', 'title', 'city'].forEach((key) => {
        if (!(this.data[key] || '').trim()) {
          errors[key] = '发布内推岗位必须填写这一项';
        }
      });
    }
    this.setData({ errors: errors, notice: '' });
    if (Object.keys(errors).length) {
      return;
    }

    const payload = { body: body, kind: this.data.isJob ? 'job' : 'post' };
    if (this.data.isJob) {
      payload.company = this.data.company.trim();
      payload.title = this.data.title.trim();
      payload.city = this.data.city.trim();
      payload.years = (this.data.years || '').trim();
    }

    this.setData({ submitting: true });
    api
      .createPost(payload)
      .then((data) => {
        this.setData({ submitting: false, posted: data });
      })
      .catch((err) => {
        // 422 机审拦截：草稿保留在 data 里，不清空输入
        this.setData({ submitting: false, notice: err.message });
      });
  },

  onBackToFeed() {
    this.resetForm();
    wx.switchTab({ url: '/pages/feed/index' });
  },

  onWriteAnother() {
    this.resetForm();
  },

  resetForm() {
    this.setData({
      body: '',
      count: 0,
      isJob: false,
      company: '',
      title: '',
      city: '',
      years: '',
      errors: {},
      notice: '',
      posted: null
    });
  }
});
