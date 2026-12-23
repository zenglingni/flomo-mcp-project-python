// P2 单独同意与证件上传：同意必须是独立弹层 + 独立按钮，并落库留痕（doc_version=v1）。
const api = require('../../utils/api');
const theme = require('../../utils/theme');

const DOC_VERSION = 'v1';

Page({
  data: {
    themeClass: theme.currentClass(),
    code: '',
    showSheet: true,
    agreed: false,
    dept: '',
    years: ['2013', '2014', '2015'],
    yearIndex: 1,
    certPath: '',
    errors: { dept: '', cert: '', code: '' },
    submitting: false
  },

  onLoad(options) {
    this.setData({ code: (options && options.code) || '', themeClass: theme.currentClass() });
  },

  onAgree() {
    api
      .consent(DOC_VERSION)
      .then(() => {
        this.setData({ agreed: true, showSheet: false });
      })
      .catch((err) => {
        wx.showModal({ title: '同意失败', content: err.message, showCancel: false });
      });
  },

  onDisagree() {
    wx.showModal({
      title: '无法继续认证',
      content: '不同意《认证信息处理说明》将无法使用本产品。',
      showCancel: false,
      success: () => wx.navigateBack()
    });
  },

  onDeptInput(event) {
    this.setData({ dept: event.detail.value, 'errors.dept': '' });
  },

  onYearChange(event) {
    this.setData({ yearIndex: Number(event.detail.value) });
  },

  onPickCert() {
    wx.chooseMedia({
      count: 1,
      mediaType: ['image'],
      sourceType: ['album', 'camera'],
      success: (res) => {
        const file = res.tempFiles[0];
        if (file.size > 5 * 1024 * 1024) {
          // 超过 5MB 先压缩，压缩失败再提示重拍
          wx.compressImage({
            src: file.tempFilePath,
            quality: 60,
            success: (out) => this.setData({ certPath: out.tempFilePath, 'errors.cert': '' }),
            fail: () => this.setData({ 'errors.cert': '图片超过 5MB 且压缩失败，请重新拍摄' })
          });
          return;
        }
        this.setData({ certPath: file.tempFilePath, 'errors.cert': '' });
      }
    });
  },

  onSubmit() {
    const dept = (this.data.dept || '').trim();
    const errors = { dept: '', cert: '', code: '' };
    if (!dept) {
      errors.dept = '请填写院系，例如 信息科学与工程学院';
    } else if (dept.length > 30) {
      errors.dept = '院系名称最多 30 字，请填写简称';
    }
    if (!this.data.certPath) {
      errors.cert = '请上传毕业证或学位证照片，审核员据此核验身份';
    }
    if (!this.data.code) {
      errors.code = '邀请码缺失，请返回上一步重新填写';
    }
    this.setData({ errors: errors });
    if (errors.dept || errors.cert || errors.code) {
      return;
    }

    this.setData({ submitting: true });
    api
      .submitVerify(this.data.certPath, {
        dept: dept,
        grad_year: this.data.years[this.data.yearIndex],
        invite_code: this.data.code
      })
      .then(() => {
        this.setData({ submitting: false });
        wx.redirectTo({ url: '/pages/status/index' });
      })
      .catch((err) => {
        this.setData({ submitting: false });
        if (err.code === 'consent_required') {
          this.setData({ showSheet: true, agreed: false });
          return;
        }
        if (err.code === 'bad_year') {
          this.setData({ 'errors.dept': err.message });
          return;
        }
        if (err.code === 'bad_cert') {
          this.setData({ 'errors.cert': err.message });
          return;
        }
        if (err.code === 'verify_pending' || err.code === 'already_verified') {
          wx.redirectTo({ url: '/pages/status/index' });
          return;
        }
        wx.showModal({ title: '提交失败', content: err.message, showCancel: false });
      });
  },

  noop() {}
});
