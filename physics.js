// Needle physics for every GUI: a damped spring with a kick on each new target and a bounce off each peg.
// Change the feel here and nowhere else. (Ported from meter-needle's Meter.jsx.)
const NeedlePhysics = (() => {
  // Tuned per 60 Hz frame on a 270-degree dial. Each page maps 0 .. SPAN onto its own dial.
  const SPAN = 270;                 // travel between the pegs
  const SPRING = 13 / 400;          // pull toward the target
  const DAMPING = 37 / 40;          // velocity kept each step
  const BOUNCE = 2 / 3;             // velocity kept off a peg
  const KICK = 0.125;               // impulse per unit of change
  const KICK_RAMP = 0.0125;         // bigger changes get a bigger kick...
  const KICK_MAX = 2;               // ...up to this multiple
  const STEP = 1000 / 60;           // fixed time step, ms (same feel on any display)
  const MAX_CATCHUP = 250;          // most time made up after a stall, ms

  // pegs: false for something with no stops (the drum meter)
  function spring({ pegs = true } = {}) {
    return {
      pos: 0, vel: 0, target: 0,
      // k: dial units per unit of pos, so that other units kick the same
      aim(next, k = 1) {
        if (next === this.target) return;
        this.target = next;
        const d = next - this.pos;
        this.vel += d * KICK * Math.min(Math.abs(d * k) * KICK_RAMP, KICK_MAX);
      },
      settle(x) { this.pos = this.target = x; this.vel = 0; },
      step() {
        this.vel = (this.vel + (this.target - this.pos) * SPRING) * DAMPING;
        this.pos += this.vel;
        if (!pegs) return;
        if (this.pos < 0) { this.pos = 0; this.vel = Math.abs(this.vel) * BOUNCE; }
        else if (this.pos > SPAN) { this.pos = SPAN; this.vel = -Math.abs(this.vel) * BOUNCE; }
      }
    };
  }

  // returns a function: given a requestAnimationFrame time, how many steps are due
  function clock() {
    let then = performance.now(), owed = 0;
    return now => {
      owed = Math.min(owed + Math.max(now - then, 0), MAX_CATCHUP);
      then = now;
      const steps = Math.floor(owed / STEP);
      owed -= steps * STEP;
      return steps;
    };
  }

  return { SPAN, spring, clock };
})();
