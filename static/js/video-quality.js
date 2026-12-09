(function () {
  'use strict';

  var STORAGE_KEY = 'pp_preview_quality';

  function getPreference() {
    try {
      return window.localStorage.getItem(STORAGE_KEY) === 'original' ? 'original' : '720p';
    } catch (_err) {
      return '720p';
    }
  }

  function setPreference(mode) {
    var normalized = mode === 'original' ? 'original' : '720p';
    try {
      window.localStorage.setItem(STORAGE_KEY, normalized);
    } catch (_err) {
      // Ignore storage errors in restricted/private contexts.
    }
    return normalized;
  }

  function getCsrfToken() {
    var input = document.querySelector('input[name="csrfmiddlewaretoken"]');
    if (input && input.value) return input.value;
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  function resolveHref(url) {
    if (!url) return '';
    try {
      return new URL(url, window.location.href).href;
    } catch (_err) {
      return url;
    }
  }

  function swapVideoSource(video, newUrl, options) {
    if (!video || !newUrl) return;
    var opts = options || {};
    var targetHref = resolveHref(newUrl);
    var currentHref = resolveHref(video.currentSrc || video.getAttribute('src') || '');
    if (currentHref === targetHref) return;

    var savedTime = Number.isFinite(video.currentTime) ? video.currentTime : 0;
    var wasPlaying = !video.paused && !video.ended;
    var playbackRate = video.playbackRate || 1;
    var preserveHash = Boolean(opts.preserveTimeFragment);

    if (preserveHash && savedTime === 0 && !wasPlaying) {
      video.src = newUrl;
      return;
    }

    var onLoaded = function () {
      if (savedTime > 0) {
        if (Number.isFinite(video.duration) && video.duration > 0) {
          video.currentTime = Math.min(savedTime, video.duration);
        } else {
          video.currentTime = savedTime;
        }
      }
      video.playbackRate = playbackRate;
      if (wasPlaying) {
        var playPromise = video.play();
        if (playPromise && typeof playPromise.catch === 'function') {
          playPromise.catch(function () {});
        }
      }
    };

    video.addEventListener('loadedmetadata', onLoaded, { once: true });
    video.src = newUrl;
    video.load();
  }

  function syncContainerVideos(container, mode) {
    if (!container) return;
    var quality = mode === 'original' ? 'original' : '720p';
    var videos = container.querySelectorAll('video[data-preview-url][data-original-url]');
    videos.forEach(function (video) {
      var hasPreview = video.dataset.hasPreview === 'true';
      var baseUrl = quality === 'original'
        ? video.dataset.originalUrl
        : (hasPreview ? video.dataset.previewUrl : video.dataset.originalUrl);
      if (!baseUrl) return;
      var suffix = video.dataset.timeFragment || '';
      swapVideoSource(video, baseUrl + suffix, { preserveTimeFragment: Boolean(suffix) });
    });
  }

  window.ppVideoQuality = {
    STORAGE_KEY: STORAGE_KEY,
    getPreference: getPreference,
    setPreference: setPreference,
    getCsrfToken: getCsrfToken,
    swapVideoSource: swapVideoSource,
    syncContainerVideos: syncContainerVideos,
  };

  window.ppVideoQualityPlayer = function (initialConfig) {
    var cfg = initialConfig || {};
    return {
      quality: getPreference(),
      previewUrl: cfg.previewUrl || cfg.originalUrl || '',
      originalUrl: cfg.originalUrl || cfg.previewUrl || '',
      hasPreview: Boolean(cfg.hasPreview),
      proxyEndpoint: cfg.proxyEndpoint || '',
      previewSize: cfg.previewSize || '',
      originalSize: cfg.originalSize || '',
      generating: false,
      _pollTimer: null,
      _pollAttempts: 0,
      _qualityListener: null,

      initPlayer() {
        var self = this;
        this._qualityListener = function (e) {
          var next = e && e.detail && e.detail.quality;
          if (!next || next === self.quality) return;
          self.quality = next === 'original' ? 'original' : '720p';
          self.applySource();
        };
        window.addEventListener('pp-video-quality-change', this._qualityListener);
      },

      destroy() {
        if (this._pollTimer) {
          clearTimeout(this._pollTimer);
          this._pollTimer = null;
        }
        if (this._qualityListener) {
          window.removeEventListener('pp-video-quality-change', this._qualityListener);
          this._qualityListener = null;
        }
      },

      get currentSrc() {
        if (this.quality === 'original') {
          return this.originalUrl;
        }
        return this.hasPreview ? this.previewUrl : this.originalUrl;
      },

      get statusLabel() {
        if (this.quality === 'original') {
          return this.originalSize ? 'Original · ' + this.originalSize : 'Original';
        }
        if (this.hasPreview) {
          return this.previewSize ? '720p · ' + this.previewSize : '720p';
        }
        if (this.generating) {
          return '720p generating… (playing original)';
        }
        return '720p pending · playing original';
      },

      setQuality(mode) {
        var next = mode === 'original' ? 'original' : '720p';
        var changed = this.quality !== next;
        this.quality = next;
        setPreference(next);
        if (changed) {
          window.dispatchEvent(new CustomEvent('pp-video-quality-change', { detail: { quality: next } }));
        }
        this.applySource();
        if (next === '720p' && !this.hasPreview && this.proxyEndpoint) {
          this.requestProxyGeneration();
        }
      },

      applySource() {
        var video = this.$refs && this.$refs.video;
        if (!video || !this.currentSrc) return;
        swapVideoSource(video, this.currentSrc);
      },

      loadAsset(asset) {
        if (this._pollTimer) {
          clearTimeout(this._pollTimer);
          this._pollTimer = null;
        }
        this.generating = false;
        this._pollAttempts = 0;
        var next = asset || {};
        this.previewUrl = next.previewUrl || next.originalUrl || '';
        this.originalUrl = next.originalUrl || next.previewUrl || '';
        this.hasPreview = Boolean(next.hasPreview);
        this.proxyEndpoint = next.proxyEndpoint || '';
        this.previewSize = next.previewSize || '';
        this.originalSize = next.originalSize || '';
        this.quality = getPreference();
      },

      requestProxyGeneration() {
        if (this.generating || this.hasPreview || !this.proxyEndpoint) return;
        var self = this;
        this.generating = true;
        fetch(this.proxyEndpoint, {
          method: 'POST',
          headers: { 'X-CSRFToken': getCsrfToken() },
          credentials: 'same-origin',
        })
          .then(function (resp) { return resp.ok ? resp.json() : null; })
          .then(function (data) {
            if (!data) {
              self.generating = false;
              return;
            }
            if (data.has_preview) {
              self._applyReadyProxy(data);
            } else {
              self._schedulePoll();
            }
          })
          .catch(function () {
            self.generating = false;
          });
      },

      _applyReadyProxy(data) {
        this.hasPreview = true;
        this.previewUrl = data.preview_url || this.previewUrl;
        this.previewSize = data.preview_size_display || this.previewSize;
        this.generating = false;
        if (this.quality === '720p') {
          this.applySource();
        }
      },

      _schedulePoll() {
        var self = this;
        if (this._pollAttempts >= 20 || !this.proxyEndpoint) {
          this.generating = false;
          return;
        }
        this._pollAttempts += 1;
        this._pollTimer = setTimeout(function () {
          if (!self.$el || !self.$el.isConnected) {
            self.generating = false;
            return;
          }
          fetch(self.proxyEndpoint, { credentials: 'same-origin' })
            .then(function (resp) { return resp.ok ? resp.json() : null; })
            .then(function (data) {
              if (data && data.has_preview) {
                self._applyReadyProxy(data);
              } else {
                self._schedulePoll();
              }
            })
            .catch(function () {
              self.generating = false;
            });
        }, 3000);
      },
    };
  };
})();
