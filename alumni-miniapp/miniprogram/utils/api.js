// 统一请求层：注入开发期登录态、剥离 {ok,data} 外壳、把后端 code 翻成可读中文。
// 页面只关心「成功拿 data / 失败拿 message」，不重复写 wx.request 样板。
const app = getApp();

// 后端未给 message 时的兜底文案（后端原则是 message 自带「发生了什么 + 怎么办」）
const FALLBACK = {
  unauthenticated: '登录状态已失效，请重新进入小程序',
  not_verified: '你的校友身份还没通过审核，暂时不能发言；请等待审核结果',
  content_rejected: '内容含违规信息，未发布；请修改后重新提交',
  moderation_unavailable: '内容安全服务暂时不可用，请稍后重试',
  invite_invalid: '邀请码不存在或已失效，请向邀请人重新获取',
  invite_exhausted: '该邀请码名额已用完，请向邀请人索要新的邀请码',
  consent_required: '请先阅读并同意《认证信息处理说明》',
  verify_pending: '你已有一份认证申请在审核中，请等待审核结果',
  already_verified: '你已通过校友认证，无需重复提交',
  bad_year: '毕业年份只支持 2013/2014/2015 届，请核对后重新提交',
  bad_cert: '证件图片不合法，请重新拍照或压缩后上传',
  dm_already_sent: '你已经就该岗位发起过私信，不能重复发起',
  dm_not_allowed: '只有内推岗位支持私信；普通帖子请直接在评论区交流',
  dm_forbidden: '你不是这条会话的参与方，无权查看或回复',
  report_duplicate: '你已经举报过这条内容，我们会在 24 小时内处理，无需重复提交',
  network: '网络异常，请检查网络后重试'
};

function openid() {
  return app.globalData.openid || wx.getStorageSync('dev_openid') || 'dev-2014';
}

function normalizeError(status, body) {
  const code = (body && body.code) || 'http_' + status;
  const message = (body && body.message) || FALLBACK[code] || '服务开小差了，请稍后重试';
  return { code: code, status: status, message: message };
}

function request(path, options) {
  const opts = options || {};
  return new Promise(function (resolve, reject) {
    wx.request({
      url: app.globalData.apiBase + path,
      method: opts.method || 'GET',
      data: opts.data,
      timeout: 15000,
      header: { 'X-Openid': openid() },
      success: function (res) {
        const body = res.data || {};
        if (body.ok) {
          resolve(body.data);
          return;
        }
        reject(normalizeError(res.statusCode, body));
      },
      fail: function () {
        reject(normalizeError(0, null));
      }
    });
  });
}

function upload(path, filePath, formData, fieldName) {
  return new Promise(function (resolve, reject) {
    wx.uploadFile({
      url: app.globalData.apiBase + path,
      filePath: filePath,
      name: fieldName || 'cert',
      formData: formData,
      timeout: 30000,
      header: { 'X-Openid': openid() },
      success: function (res) {
        let body = {};
        try {
          body = JSON.parse(res.data || '{}');
        } catch (error) {
          reject({ code: 'bad_response', status: res.statusCode, message: '服务返回格式异常，请稍后重试' });
          return;
        }
        if (body.ok) {
          resolve(body.data);
          return;
        }
        reject(normalizeError(res.statusCode, body));
      },
      fail: function () {
        reject(normalizeError(0, null));
      }
    });
  });
}

function timeAgo(ts) {
  if (!ts) {
    return '';
  }
  const then = new Date(ts.replace(/-/g, '/')).getTime();
  if (isNaN(then)) {
    return ts;
  }
  const diff = Math.max(0, Date.now() - then);
  const minute = 60 * 1000;
  if (diff < minute) {
    return '刚刚';
  }
  if (diff < 60 * minute) {
    return Math.floor(diff / minute) + ' 分钟前';
  }
  if (diff < 24 * 60 * minute) {
    return Math.floor(diff / (60 * minute)) + ' 小时前';
  }
  return ts.slice(0, 10);
}

module.exports = {
  request: request,
  upload: upload,
  timeAgo: timeAgo,
  // 后端只回相对路径（/media/xxx.jpg），展示前统一拼上服务地址
  mediaUrl: function (path) {
    if (!path) {
      return '';
    }
    if (path.indexOf('http') === 0) {
      return path;
    }
    return app.globalData.apiBase + path;
  },
  updateProfile: function (nickname) {
    return request('/api/me/profile', { method: 'POST', data: { nickname: nickname } });
  },
  uploadAvatar: function (filePath) {
    return upload('/api/me/avatar', filePath, {}, 'avatar');
  },
  me: function () {
    return request('/api/me');
  },
  checkInvite: function (code) {
    return request('/api/invites/check', { method: 'POST', data: { code: code } });
  },
  consent: function (docVersion) {
    return request('/api/consent', { method: 'POST', data: { doc_version: docVersion } });
  },
  submitVerify: function (filePath, form) {
    return upload('/api/verify', filePath, form);
  },
  feed: function (filter, cursor) {
    let query = '/api/feed?filter=' + (filter === 'job' ? 'job' : 'all');
    if (cursor) {
      query += '&cursor=' + cursor;
    }
    return request(query);
  },
  postDetail: function (id) {
    return request('/api/posts/' + id);
  },
  createPost: function (payload) {
    return request('/api/posts', { method: 'POST', data: payload });
  },
  addComment: function (id, body) {
    return request('/api/posts/' + id + '/comments', { method: 'POST', data: { body: body } });
  },
  toggleLike: function (id) {
    return request('/api/posts/' + id + '/like', { method: 'POST' });
  },
  // 收藏 / 取消收藏：与点赞同一套「重复调用即反选」约定，返回 { post_id, favorited, favorites }
  toggleFavorite: function (id) {
    return request('/api/posts/' + id + '/favorite', { method: 'POST' });
  },
  // 我的收藏列表：仅本人可见，按收藏时间倒序；条目字段与信息流一致
  favorites: function () {
    return request('/api/favorites');
  },
  startDm: function (jobId, body) {
    return request('/api/jobs/' + jobId + '/dm', { method: 'POST', data: { body: body } });
  },
  getThread: function (threadId) {
    return request('/api/dm/' + threadId);
  },
  replyDm: function (threadId, body) {
    return request('/api/dm/' + threadId + '/messages', { method: 'POST', data: { body: body } });
  },
  report: function (payload) {
    return request('/api/reports', { method: 'POST', data: payload });
  },
  toggleBlock: function (blockedId) {
    return request('/api/blocks', { method: 'POST', data: { blocked_id: blockedId } });
  },
  deleteAccount: function () {
    return request('/api/account/delete', { method: 'POST' });
  }
};
