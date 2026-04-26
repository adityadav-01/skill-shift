/**
 * Skill Shift — main.js
 * Handles: tag input, autocomplete, dark mode, loaders, drag-drop, smooth scroll
 */

/* ═══════════════════════════════════════════════════════════
   1. DARK MODE
   ═══════════════════════════════════════════════════════════ */
(function initTheme() {
  const saved = localStorage.getItem('skillshift-theme') || 'light';
  document.documentElement.setAttribute('data-theme', saved);
  updateThemeIcon(saved);
})();

function updateThemeIcon(theme) {
  const icon = document.getElementById('themeIcon');
  if (!icon) return;
  icon.className = theme === 'dark' ? 'bi bi-sun-fill' : 'bi bi-moon-fill';
}

document.addEventListener('DOMContentLoaded', () => {
  const btn = document.getElementById('themeToggle');
  if (btn) {
    btn.addEventListener('click', () => {
      const current = document.documentElement.getAttribute('data-theme') || 'light';
      const next    = current === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('skillshift-theme', next);
      updateThemeIcon(next);
    });
  }
});


/* ═══════════════════════════════════════════════════════════
   2. TAG INPUT SYSTEM
   ═══════════════════════════════════════════════════════════ */
const tags = new Set();

function renderTags() {
  const container = document.getElementById('tagsContainer');
  if (!container) return;
  container.innerHTML = '';
  tags.forEach(tag => {
    const el = document.createElement('span');
    el.className = 'skill-tag-input';
    el.innerHTML = `${tag} <button type="button" onclick="removeTag('${tag}')" aria-label="Remove ${tag}">&times;</button>`;
    container.appendChild(el);
  });
  syncHidden();
}

function addTag(skill) {
  if (!skill) return;
  const normalized = skill.trim().toLowerCase();
  if (!normalized) return;
  // Split on comma in case user pastes "python, sql"
  normalized.split(',').forEach(s => {
    const clean = s.trim();
    if (clean && !tags.has(clean)) {
      tags.add(clean);
    }
  });
  renderTags();
  const input = document.getElementById('tagInput');
  if (input) { input.value = ''; input.focus(); }
  closeAutocomplete();
}

function removeTag(skill) {
  tags.delete(skill);
  renderTags();
}

function syncHidden() {
  const hidden = document.getElementById('skillsHidden');
  if (hidden) hidden.value = Array.from(tags).join(', ');
}

// Called by form onsubmit — ensures hidden field is populated
function prepareSkillsSubmit() {
  // Also parse anything still typed in the text input
  const input = document.getElementById('tagInput');
  if (input && input.value.trim()) {
    addTag(input.value);
  }
  syncHidden();

  const hidden = document.getElementById('skillsHidden');
  if (!hidden || !hidden.value.trim()) {
    // Show inline error instead of submitting
    const wrap = document.getElementById('tagWrap');
    if (wrap) {
      wrap.classList.add('tag-input-error');
      let err = document.getElementById('tagError');
      if (!err) {
        err = document.createElement('div');
        err.id = 'tagError';
        err.className = 'text-danger small mt-1';
        err.textContent = 'Please add at least one skill before analyzing.';
        wrap.parentNode.insertBefore(err, wrap.nextSibling);
      }
    }
    return false; // prevent submit
  }

  // Show loader
  const form = document.getElementById('skillsForm');
  if (form) showLoader(form);
  return true;
}

document.addEventListener('DOMContentLoaded', () => {
  const tagInput = document.getElementById('tagInput');
  if (!tagInput) return;

  tagInput.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ',') {
      e.preventDefault();
      const val = tagInput.value.trim().replace(/,$/, '');
      if (val) addTag(val);
    } else if (e.key === 'Backspace' && tagInput.value === '' && tags.size > 0) {
      // Remove last tag on backspace
      const last = Array.from(tags).pop();
      removeTag(last);
    }
  });

  tagInput.addEventListener('input', () => {
    // Clear error state
    const wrap = document.getElementById('tagWrap');
    if (wrap) wrap.classList.remove('tag-input-error');
    const err = document.getElementById('tagError');
    if (err) err.remove();

    showAutocomplete(tagInput.value.trim().toLowerCase());
  });

  // Close autocomplete on outside click
  document.addEventListener('click', e => {
    if (!e.target.closest('#tagWrap') && !e.target.closest('#autocompleteList')) {
      closeAutocomplete();
    }
  });
});


/* ═══════════════════════════════════════════════════════════
   3. AUTOCOMPLETE
   ═══════════════════════════════════════════════════════════ */
function showAutocomplete(query) {
  const list = document.getElementById('autocompleteList');
  if (!list) return;

  if (!query || query.length < 1) {
    closeAutocomplete();
    return;
  }

  // ALL_SKILLS is injected by the template
  const source = (typeof ALL_SKILLS !== 'undefined') ? ALL_SKILLS : [];
  const matches = source
    .filter(s => s.includes(query) && !tags.has(s))
    .slice(0, 8);

  if (matches.length === 0) {
    closeAutocomplete();
    return;
  }

  list.innerHTML = matches.map(s => {
    // Highlight matching part
    const idx   = s.indexOf(query);
    const before = s.slice(0, idx);
    const match  = s.slice(idx, idx + query.length);
    const after  = s.slice(idx + query.length);
    return `<div class="ac-item" onclick="addTag('${s}')">
              ${before}<strong>${match}</strong>${after}
            </div>`;
  }).join('');

  list.style.display = 'block';
}

function closeAutocomplete() {
  const list = document.getElementById('autocompleteList');
  if (list) list.style.display = 'none';
}


/* ═══════════════════════════════════════════════════════════
   4. LOADING SPINNER  +  TIMEOUT GUARD
   ═══════════════════════════════════════════════════════════ */
function showLoader(form) {
  const btn = form.querySelector('.btn-with-loader');
  if (!btn) return;
  btn.querySelector('.btn-text')?.classList.add('d-none');
  btn.querySelector('.btn-loader')?.classList.remove('d-none');
  btn.disabled = true;

  // Safety timeout — if server hasn't responded in 20 s, re-enable the button
  // and show a friendly message so the user is never stuck on infinite loading.
  setTimeout(() => {
    if (btn.disabled) {
      btn.disabled = false;
      btn.querySelector('.btn-text')?.classList.remove('d-none');
      btn.querySelector('.btn-loader')?.classList.add('d-none');

      // Show a non-blocking toast / alert
      const container = document.querySelector('.container') || document.body;
      const existing  = document.getElementById('timeoutAlert');
      if (!existing) {
        const alert = document.createElement('div');
        alert.id        = 'timeoutAlert';
        alert.className = 'alert alert-warning alert-dismissible fade show rounded-3 shadow-sm mt-3';
        alert.innerHTML = `<i class="bi bi-exclamation-triangle-fill me-2"></i>
          <strong>Taking longer than expected.</strong>
          Please check your connection and try again.
          <button type="button" class="btn-close" data-bs-dismiss="alert"></button>`;
        container.prepend(alert);
      }
    }
  }, 20000); // 20-second timeout
}


/* ═══════════════════════════════════════════════════════════
   5. FILE UPLOAD ZONE
   ═══════════════════════════════════════════════════════════ */
document.addEventListener('DOMContentLoaded', () => {
  const cvFile    = document.getElementById('cvFile');
  const uploadText = document.getElementById('uploadText');
  const uploadZone = document.getElementById('uploadZone');
  if (!cvFile || !uploadZone) return;

  cvFile.addEventListener('change', function () {
    if (this.files.length > 0) {
      uploadText.textContent = this.files[0].name;
      uploadZone.classList.add('upload-zone-active');
    }
  });

  uploadZone.addEventListener('dragover', e => {
    e.preventDefault();
    uploadZone.classList.add('drag-over');
  });
  uploadZone.addEventListener('dragleave', () => {
    uploadZone.classList.remove('drag-over');
  });
  uploadZone.addEventListener('drop', e => {
    e.preventDefault();
    uploadZone.classList.remove('drag-over');
    const file = e.dataTransfer.files[0];
    if (file && file.type === 'application/pdf') {
      // Assign to file input via DataTransfer
      const dt = new DataTransfer();
      dt.items.add(file);
      cvFile.files = dt.files;
      uploadText.textContent = file.name;
      uploadZone.classList.add('upload-zone-active');
    }
  });
});


/* ═══════════════════════════════════════════════════════════
   6. SMOOTH SCROLL
   ═══════════════════════════════════════════════════════════ */
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('a.scroll-to, a[href^="#"]').forEach(a => {
    a.addEventListener('click', e => {
      const href = a.getAttribute('href');
      if (!href || href === '#') return;
      const target = document.querySelector(href);
      if (target) {
        e.preventDefault();
        target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    });
  });
});


/* ═══════════════════════════════════════════════════════════
   7. NAVBAR SCROLL EFFECT
   ═══════════════════════════════════════════════════════════ */
window.addEventListener('scroll', () => {
  const nav = document.getElementById('mainNav');
  if (!nav) return;
  nav.classList.toggle('nav-scrolled', window.scrollY > 20);
});


/* ═══════════════════════════════════════════════════════════
   8. AUTO-DISMISS FLASH ALERTS
   ═══════════════════════════════════════════════════════════ */
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.alert:not(.alert-permanent)').forEach(alert => {
    setTimeout(() => {
      const bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
      bsAlert?.close();
    }, 5000);
  });
});
