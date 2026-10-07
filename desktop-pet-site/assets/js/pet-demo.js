/* ============================================================================
 * pet-demo.js —— 桌宠实时演示
 * ----------------------------------------------------------------------------
 * 用 CSS + 定时器复刻课程里讲的那套逻辑：状态机、朝向、边界掉头、拖动。
 * 目的是让学员在第一课就看见"目标长什么样"，而不是对着文字想象。
 *
 * 对照关系：
 *   这里的 tick()      ≈ 骨架里的 Brain._tick
 *   pickAction()       ≈ 带权重的行为选择
 *   clampX()           ≈ _clamp_to_screen / 边界收拢
 * ==========================================================================*/

(function () {
  'use strict';

  const WEIGHTS = [['IDLE', 55], ['WALK', 35], ['PAUSE', 10]];
  const SPEED = 1.6;          // 每 tick 移动的像素

  function pickAction(roll) {
    let total = 0;
    for (const w of WEIGHTS) total += w[1];
    const target = roll * total;
    let acc = 0;
    for (const w of WEIGHTS) {
      acc += w[1];
      if (target < acc) return w[0];
    }
    return 'IDLE';
  }

  function mount(host) {
    if (!host || host.dataset.mounted) return;
    host.dataset.mounted = '1';

    host.innerHTML = `
      <div class="demo-stage" data-stage>
        <div class="gridlines"></div>
        <div class="floor"></div>
        <div class="bubble" data-bubble style="left:40px;opacity:0">待机中</div>
        <div class="readout" data-readout></div>
        <div class="demo-pet" data-pet>
          <div class="shadow"></div>
          <div class="body"></div>
        </div>
      </div>
      <div class="demo-controls">
        <button class="btn sm" data-act="walk">让它走一走</button>
        <button class="btn sm" data-act="drag">被拖拽</button>
        <button class="btn sm" data-act="reset">归位</button>
        <button class="btn ghost sm" data-act="pause">暂停</button>
        <span class="faint" style="font-size:12.5px">也可以直接按住它拖走</span>
      </div>`;

    const stage = host.querySelector('[data-stage]');
    const pet = host.querySelector('[data-pet]');
    const bubble = host.querySelector('[data-bubble]');
    const readout = host.querySelector('[data-readout]');

    const state = {
      x: 40,
      facing: 1,
      action: 'IDLE',
      timer: 0,
      duration: 90,
      paused: false,
      dragging: false,
      dragOffset: 0,
      ticks: 0,
    };

    const maxX = () => Math.max(20, stage.clientWidth - pet.offsetWidth - 12);

    function say(text) {
      bubble.textContent = text;
      bubble.style.opacity = '1';
    }

    function clampX(v) {
      return Math.max(6, Math.min(maxX(), v));
    }

    function render() {
      pet.style.left = state.x + 'px';
      pet.style.transform = state.facing < 0 ? 'scaleX(-1)' : 'scaleX(1)';
      pet.classList.toggle('walking', state.action === 'WALK' && !state.dragging);
      pet.classList.toggle('dragged', state.dragging);
      readout.innerHTML = `state = ${state.action}<br>facing = ${state.facing}<br>`
        + `x = ${Math.round(state.x)}<br>ticks = ${state.ticks}`;
    }

    function chooseNext() {
      state.action = pickAction(Math.random());
      if (state.action === 'WALK') {
        if (Math.random() < 0.5) state.facing *= -1;
        state.duration = 60 + Math.random() * 120;
        say('走路中 →');
      } else if (state.action === 'PAUSE') {
        state.duration = 40 + Math.random() * 60;
        say('歇一会儿');
      } else {
        state.duration = 60 + Math.random() * 120;
        say('待机中');
      }
      state.timer = 0;
    }

    function tick() {
      state.ticks++;
      if (state.paused || state.dragging) { render(); return; }

      state.timer++;
      if (state.timer > state.duration) chooseNext();

      if (state.action === 'WALK') {
        const next = state.x + SPEED * state.facing;
        if (next <= 6) {
          state.x = 6;
          state.facing = 1;
          chooseNext();
        } else if (next >= maxX()) {
          state.x = maxX();
          state.facing = -1;
          chooseNext();
        } else {
          state.x = next;
        }
      }
      render();
    }

    const timerId = setInterval(tick, 50);

    // --- 拖动：和课程里一样，用「鼠标 - 窗口」的偏移量 -------------------
    const onDown = (e) => {
      const rect = pet.getBoundingClientRect();
      state.dragging = true;
      state.dragOffset = e.clientX - rect.left;
      pet.setPointerCapture && pet.setPointerCapture(e.pointerId);
      say('被拖拽中');
      e.preventDefault();
    };
    const onMove = (e) => {
      if (!state.dragging) return;
      const stageRect = stage.getBoundingClientRect();
      state.x = clampX(e.clientX - stageRect.left - state.dragOffset);
      render();
    };
    const onUp = () => {
      if (!state.dragging) return;
      state.dragging = false;
      state.action = 'IDLE';
      state.timer = 0;
      state.duration = 40;
      say('落地');
      render();
    };

    pet.addEventListener('pointerdown', onDown);
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);

    host.querySelector('[data-act="walk"]').addEventListener('click', () => {
      state.action = 'WALK';
      state.timer = 0;
      state.duration = 90;
      say('走路中 →');
      render();
    });
    host.querySelector('[data-act="drag"]').addEventListener('click', () => {
      state.dragging = true;
      say('被拖拽中');
      render();
      setTimeout(() => {
        state.dragging = false;
        state.action = 'IDLE';
        say('落地');
        render();
      }, 900);
    });
    host.querySelector('[data-act="reset"]').addEventListener('click', () => {
      state.x = 40;
      state.facing = 1;
      state.action = 'IDLE';
      state.paused = false;
      say('待机中');
      render();
    });
    const pauseBtn = host.querySelector('[data-act="pause"]');
    pauseBtn.addEventListener('click', () => {
      state.paused = !state.paused;
      pauseBtn.textContent = state.paused ? '继续' : '暂停';
      say(state.paused ? '已暂停' : '待机中');
      render();
    });

    // 尊重系统的"减少动态效果"设置
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      clearInterval(timerId);
      say('已按系统设置关闭动画');
    }

    render();
  }

  window.PetDemo = { mount };
})();
