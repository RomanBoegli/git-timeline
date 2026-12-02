(function () {
  'use strict';

  // ---------------------------------------------------------------------------------------------
  // Flags that automated checks read: how many script errors happened, and whether the page is drawn
  // ---------------------------------------------------------------------------------------------
  var root = document.documentElement;
  var errorCount = 0;
  function noteError() {
    errorCount += 1;
    root.setAttribute('data-errors', String(errorCount));
  }
  root.setAttribute('data-errors', '0');
  window.addEventListener('error', noteError);
  window.addEventListener('unhandledrejection', noteError);

  var payload = JSON.parse(document.getElementById('payload').textContent);
  var meta = payload.meta;
  var DAY = 86400000;
  var HOUR = 3600000;
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var SYMBOLS = ['circle', 'square', 'diamond', 'cross', 'x', 'triangle-up'];
  // 8 hues in 3 tones. A repository keeps its slot between runs, so slot order must never change.
  var PALETTE = {
    light: [
      '#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948',
      '#03478f', '#a73b04', '#00764f', '#a97204', '#aa4c71', '#014b01', '#381b95', '#a10f1c',
      '#7eace8', '#feb397', '#92d9b6', '#fece8c', '#fec3d6', '#71ad6c', '#918fe3', '#fb9992'
    ],
    // the same hues, stepped for a dark surface
    dark: [
      '#3987e5', '#d95926', '#199e70', '#c98500', '#d55181', '#0ca30c', '#9085e9', '#e66767',
      '#1d66b9', '#ae3c03', '#017954', '#9e6700', '#aa3462', '#067d06', '#7065be', '#ba4a4b',
      '#8fbefb', '#f6a486', '#8bcbac', '#eec28a', '#f49eb7', '#89d083', '#c6c3fe', '#feb4b1'
    ]
  };
  var DIMMED_OPACITY = 0.12;
  var SORTS = ['recent', 'name', 'commits', 'lines', 'pending'];

  // What the reader has chosen. "range" is the part of the timeline that is visible.
  var state = { hidden: {}, sort: 'recent', highlight: null, range: null, query: '', theme: 'auto' };

  // ---------------------------------------------------------------------------------------------
  // Data. Times are local wall-clock strings ("YYYY-MM-DD HH:MM:SS") and are never given to Date
  // as local times, so the report reads the same in every time zone.
  // ---------------------------------------------------------------------------------------------
  var repos = payload.repos.map(function (repo, index) {
    var folder = payload.folders[repo.folder];
    return {
      index: index,
      folder: folder,
      folderIndex: repo.folder,
      name: repo.name,
      label: folder + '/' + repo.name,
      branches: repo.branches,
      pending: repo.pending,
      colour: repo.colour,
      commits: [],
      total: { count: 0, lines: 0, last: '' },
      inView: { count: 0, lines: 0, last: '' }
    };
  });
  var commits = payload.commits.map(function (row) {
    var commit = {
      repo: repos[row[0]],
      when: row[1],
      hash: row[2],
      committer: row[3],
      branches: row[4],
      insertions: row[5],
      deletions: row[6],
      files: row[7],
      merge: row[8] === 1,
      message: row[9]
    };
    commit.lines = commit.insertions + commit.deletions;
    commit.repo.commits.push(commit);
    return commit;
  });
  repos.forEach(function (repo) {
    repo.commits.forEach(function (commit) {
      repo.total.count += 1;
      repo.total.lines += commit.lines;
      if (commit.when > repo.total.last) {
        repo.total.last = commit.when;
      }
    });
  });

  function pad(value) {
    return value < 10 ? '0' + value : String(value);
  }

  // Wall-clock string -> milliseconds on an imaginary UTC clock (and back), for date arithmetic only
  function toMs(text) {
    return Date.UTC(
      +text.slice(0, 4), +text.slice(5, 7) - 1, +text.slice(8, 10),
      +text.slice(11, 13) || 0, +text.slice(14, 16) || 0, +text.slice(17, 19) || 0
    );
  }
  function fromMs(ms) {
    var d = new Date(ms);
    return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) + ' ' +
      pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()) + ':' + pad(d.getUTCSeconds());
  }
  // Plotly reports axis ranges as "2026-12-01", "2026-12-01 08:30", with fractions, or as a number
  function normaliseTime(value) {
    if (typeof value === 'number') {
      return fromMs(value);
    }
    var text = String(value).replace('T', ' ').slice(0, 19);
    return text + '0000-01-01 00:00:00'.slice(text.length);
  }
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  function shortDateTime(text) {
    return MONTHS[+text.slice(5, 7) - 1] + ' ' + (+text.slice(8, 10)) + ', ' + text.slice(11, 16);
  }

  // ---------------------------------------------------------------------------------------------
  // Text. Everything from a repository is untrusted: the page only ever inserts it with
  // textContent, and Plotly (whose hover text understands some HTML) only gets it escaped.
  // ---------------------------------------------------------------------------------------------
  function escapeForPlotly(text) {
    return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function collapse(text) {
    return String(text).split(/\s+/).filter(Boolean).join(' ');
  }
  function truncate(text, max) {
    return text.length > max ? text.slice(0, max - 3).replace(/\s+$/, '') + '...' : text;
  }
  function formatNumber(value) {
    return value.toLocaleString('en-US');
  }
  function plural(count, word) {
    return formatNumber(count) + ' ' + word + (count === 1 ? '' : 's');
  }
  function changeText(commit) {
    if (commit.merge) {
      return 'merge commit';
    }
    var files = commit.files === 1 ? '1 file' : formatNumber(commit.files) + ' files';
    return '+' + formatNumber(commit.insertions) + ' / −' + formatNumber(commit.deletions) + ' lines in ' + files;
  }
  function repoTitle(repo) {
    return (repo.pending ? '* ' : '') + repo.label;
  }
  function element(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined) {
      node.textContent = text;
    }
    return node;
  }

  // Marker diameter in pixels: grows with the order of magnitude of the changed lines
  function markerSize(lines) {
    return 7 + 3.5 * Math.min(Math.log10(1 + lines), 4);
  }

  // ---------------------------------------------------------------------------------------------
  // Preferences survive in the browser where that is possible; the page works the same without
  // ---------------------------------------------------------------------------------------------
  function readPreference(name) {
    try {
      return window.localStorage.getItem('git-timeline:' + name);
    } catch (error) {
      return null;
    }
  }
  function writePreference(name, value) {
    try {
      window.localStorage.setItem('git-timeline:' + name, value);
    } catch (error) {
      // private windows and some file:// setups refuse storage
    }
  }
  // Options in the address (#name=value&...), used for links and automated checks
  function readOptions() {
    var options = {};
    location.hash.replace(/^#/, '').split('&').filter(Boolean).forEach(function (part) {
      var pieces = part.split('=');
      options[decodeURIComponent(pieces[0])] = decodeURIComponent(pieces.slice(1).join('=') || '');
    });
    return options;
  }
  var options = readOptions();

  // ---------------------------------------------------------------------------------------------
  // Theme: colours live in CSS custom properties; Plotly needs them as plain values
  // ---------------------------------------------------------------------------------------------
  function token(name) {
    return getComputedStyle(root).getPropertyValue(name).trim();
  }
  // "auto" follows the system setting, also when that changes while the page is open
  var systemDark = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  function activeTheme() {
    if (state.theme === 'auto') {
      return systemDark && systemDark.matches ? 'dark' : 'light';
    }
    return state.theme;
  }
  function markTheme() {
    if (state.theme === 'auto') {
      root.removeAttribute('data-theme');
    } else {
      root.setAttribute('data-theme', state.theme);
    }
  }
  function repoColour(repo) {
    var colours = PALETTE[activeTheme()];
    return colours[repo.colour % colours.length];
  }
  // Markers are slightly see-through, so that overlapping commits stay visible
  function markerOpacity() {
    return +token('--chart-marker-opacity') || 0.68;
  }
  function repoSymbol(repo) {
    return SYMBOLS[repo.folderIndex % SYMBOLS.length];
  }

  // ---------------------------------------------------------------------------------------------
  // Timeline
  // ---------------------------------------------------------------------------------------------
  var timeline = document.getElementById('timeline');

  // The y axis has one category per minute, so a commit sits exactly at its time of day
  function minuteCategories() {
    var seen = {};
    var all = [];
    var hours = [];
    for (var minute = meta.startHour * 60; minute <= (meta.endHour + 1) * 60; minute += 1) {
      var label = pad(Math.floor(minute / 60) % 24) + ':' + pad(minute % 60);
      if (seen[label]) {
        continue;  // the closing 00:00 when the range covers the whole day
      }
      seen[label] = true;
      all.push(label);
      if (minute % 60 === 0) {
        hours.push(label);
      }
    }
    return { all: all, hours: hours };
  }

  var lastCommitTime = commits.reduce(function (latest, commit) {
    return commit.when > latest ? commit.when : latest;
  }, commits[0].when);

  var firstCommitTime = commits.reduce(function (earliest, commit) {
    return commit.when < earliest ? commit.when : earliest;
  }, commits[0].when);

  // Every preset ends one day after the latest commit and reaches back the given number of days
  // from it. "7 days" is the view the report opens with; the range slider reaches the rest.
  var PRESETS = [7, 14, 30].filter(function (days) { return days < meta.days; }).concat(['all']);
  function presetRange(preset) {
    var end = toMs(lastCommitTime) + DAY;
    if (preset === 'all') {
      return [fromMs(toMs(firstCommitTime) - DAY / 2), fromMs(end)];
    }
    return [fromMs(end - (preset + 1) * DAY), fromMs(end)];
  }
  function initialRange() {
    var asked = options.range === 'all' ? 'all' : +options.range;
    return presetRange(PRESETS.indexOf(asked) >= 0 ? asked : 7);
  }
  function activePreset() {
    var from = toMs(state.range[0]);
    var to = toMs(state.range[1]);
    var match = PRESETS.filter(function (preset) {
      var range = presetRange(preset);
      return Math.abs(toMs(range[0]) - from) < 60000 && Math.abs(toMs(range[1]) - to) < 60000;
    });
    return match.length ? match[0] : null;
  }

  // The x axis is labelled in two rows: hours directly under the plot, days below them. How
  // densely each row can be labelled depends on the zoom and on the width of the plot.
  function axisSteps(range, width) {
    var pixelsPerDay = width / ((toMs(range[1]) - toMs(range[0])) / DAY);
    var hours = [1, 2, 3, 6, 12].filter(function (step) { return pixelsPerDay * step / 24 >= 26; })[0];
    var days = [1, 2, 7, 14].filter(function (step) { return pixelsPerDay * step >= 88; })[0];
    return { hours: hours || null, days: days || 28 };
  }
  function axisSettings(steps) {
    return {
      'xaxis.dtick': steps.days * DAY,
      // a single day is labelled in the middle of its column, longer steps at the line they start on
      'xaxis.ticklabelmode': steps.days === 1 ? 'period' : 'instant',
      'xaxis.ticklabelstandoff': steps.hours ? 16 : 0,
      'xaxis2.dtick': (steps.hours || 12) * HOUR,
      'xaxis2.showticklabels': !!steps.hours,
      'xaxis2.showgrid': !!steps.hours
    };
  }

  function buildTraces() {
    var traces = repos.map(function (repo) {
      return {
        type: 'scatter',
        mode: 'markers',
        name: escapeForPlotly(repoTitle(repo) + ' (' + repo.branches.join(', ') + ')'),
        visible: !state.hidden[repo.index],
        // The full timestamp is used on purpose: within a day, commits drift to the right as time passes
        x: repo.commits.map(function (commit) { return commit.when; }),
        y: repo.commits.map(function (commit) { return commit.when.slice(11, 16); }),
        // Plotly still reports which commit is under the pointer; the page draws its own hover card
        hoverinfo: 'none',
        marker: {
          color: repoColour(repo),
          symbol: repoSymbol(repo),
          // The sizes are pixel diameters, independent of the other commits
          size: repo.commits.map(function (commit) { return markerSize(commit.lines); }),
          sizemode: 'diameter',
          sizeref: 1,
          opacity: markerOpacity(),
          line: { color: token('--chart-outline'), width: 1.25 }
        }
      };
    });
    // Plotly only draws an axis that some trace uses; this empty one carries the row of hours
    traces.push({ type: 'scatter', mode: 'markers', x: [lastCommitTime], y: [null], xaxis: 'x2', hoverinfo: 'skip' });
    return traces;
  }

  function buildLayout() {
    var minutes = minuteCategories();
    var ink = token('--chart-ink');
    var surface = token('--chart-surface');
    var range = state.range || initialRange();
    // before the first drawing the plot's width is not known yet: the container minus the margins
    var plotWidth = timeline._fullLayout ? timeline._fullLayout.xaxis._length : Math.max(timeline.clientWidth - 100, 200);
    state.steps = axisSteps(range, plotWidth);
    var steps = axisSettings(state.steps);
    return {
      autosize: true,
      showlegend: false,  // the repository list beside the chart takes its place
      margin: { l: 72, r: 28, t: 24, b: 8 },
      font: { color: ink },
      paper_bgcolor: surface,
      plot_bgcolor: surface,
      hovermode: 'closest',
      // lower row: days
      xaxis: {
        range: range,
        tickmode: 'linear',
        tick0: '2000-01-03',  // a Monday at midnight, so that weekly steps start on Mondays
        dtick: steps['xaxis.dtick'],
        ticklabelmode: steps['xaxis.ticklabelmode'],
        ticklabelstandoff: steps['xaxis.ticklabelstandoff'],
        tickformat: '%b %d (%a)\n%Y',
        gridcolor: token('--chart-grid-x'),
        // every midnight stays visible as a faint line when only some days are labelled
        minor: { tick0: '2000-01-03', dtick: DAY, showgrid: true, gridcolor: token('--chart-grid-hour'), ticks: '' },
        linecolor: surface,
        zeroline: false,
        ticks: '',
        automargin: true,
        rangeslider: {
          visible: true,
          bgcolor: token('--chart-slider'),
          bordercolor: token('--chart-slider-border'),
          borderwidth: 1,
          thickness: 0.08
        }
      },
      // upper row: hours of the day, on a second axis that always shows the same range
      xaxis2: {
        overlaying: 'x',
        matches: 'x',
        side: 'bottom',
        tickmode: 'linear',
        tick0: '2000-01-03',
        dtick: steps['xaxis2.dtick'],
        showticklabels: steps['xaxis2.showticklabels'],
        tickformat: '%H',
        tickfont: { size: 10, color: token('--chart-ink-quiet') },
        showgrid: steps['xaxis2.showgrid'],
        gridcolor: token('--chart-grid-hour'),
        zeroline: false,
        showline: false,
        ticks: ''
      },
      yaxis: {
        title: { text: 'Time of Day', standoff: 15 },
        type: 'category',
        categoryorder: 'array',
        categoryarray: minutes.all,
        tickvals: minutes.hours,
        gridcolor: token('--chart-grid-y'),
        linecolor: surface,
        ticks: '',
        automargin: true
      }
    };
  }

  function visibleRange() {
    var axis = (timeline._fullLayout || timeline.layout).xaxis;
    return [normaliseTime(axis.range[0]), normaliseTime(axis.range[1])];
  }

  // The first traces are the repositories, in order; the trace after them only carries an axis
  var repoTraces = repos.map(function (repo) { return repo.index; });

  function applyVisibility() {
    Plotly.restyle(timeline, { visible: repos.map(function (repo) { return !state.hidden[repo.index]; }) }, repoTraces);
  }

  // Dimming uses the traces' own opacity, which Plotly can change without recalculating anything
  function applyHighlight() {
    Plotly.restyle(timeline, {
      opacity: repos.map(function (repo) {
        return state.highlight === null || state.highlight === repo.index ? 1 : DIMMED_OPACITY;
      })
    }, repoTraces);
  }

  // ---------------------------------------------------------------------------------------------
  // Hover card: what the commit under the pointer is, drawn by the page instead of by Plotly.
  // All text is inserted with textContent, so nothing a repository contains can become markup.
  // ---------------------------------------------------------------------------------------------
  var tip = document.getElementById('commit-tip');
  var ring = document.getElementById('hover-ring');
  var tipTimer = null;

  function tipFacts(commit) {
    var lines = commit.message.split('\n');
    return {
      repo: commit.repo.label,
      pending: commit.repo.pending,
      subject: collapse(lines[0]),
      body: truncate(collapse(lines.slice(1).join(' ')), 180),
      when: WEEKDAYS[weekdayOf(commit.when)] + ', ' + MONTHS[+commit.when.slice(5, 7) - 1] + ' ' +
        (+commit.when.slice(8, 10)) + ', ' + commit.when.slice(0, 4) + ' · ' + commit.when.slice(11, 16),
      branches: commit.branches,
      change: changeText(commit),
      hash: commit.hash.slice(0, 8),
      committer: commit.committer
    };
  }

  // Five blocks, split by the share of added and removed lines
  function diffstat(commit) {
    var holder = element('span', 'diffstat');
    var added = 0;
    var removed = 0;
    if (commit.lines > 0) {
      added = Math.round(5 * commit.insertions / commit.lines);
      added = Math.min(Math.max(added, commit.insertions ? 1 : 0), commit.deletions ? 4 : 5);
      removed = 5 - added;
    }
    for (var block = 0; block < 5; block += 1) {
      holder.appendChild(element('i', block < added ? 'is-added' : block < added + removed ? 'is-removed' : ''));
    }
    return holder;
  }

  function fillTip(commit) {
    var facts = tipFacts(commit);
    tip.textContent = '';
    var head = element('div', 'tip-head');
    head.appendChild(swatch(commit.repo));
    head.appendChild(element('span', 'tip-repo', facts.repo));
    if (facts.pending) {
      head.appendChild(element('span', 'badge', 'pending'));
    }
    tip.appendChild(head);
    tip.appendChild(element('p', 'tip-subject', facts.subject));
    if (facts.body) {
      tip.appendChild(element('p', 'tip-body', facts.body));
    }
    var list = element('dl', 'tip-facts');
    function fact(name, value, className) {
      list.appendChild(element('dt', '', name));
      var cell = element('dd', className || '', value);
      list.appendChild(cell);
      return cell;
    }
    fact('When', facts.when);
    fact('Branch', facts.branches);
    var change = fact('Change', facts.change);
    if (!commit.merge) {
      change.appendChild(diffstat(commit));
    }
    fact('Commit', facts.hash, 'tip-hash');
    fact('Committer', facts.committer);
    tip.appendChild(list);
  }

  function showTip(commit, point) {
    window.clearTimeout(tipTimer);
    var frame = timeline.getBoundingClientRect();
    var x = point.xaxis._offset + point.xaxis.d2p(point.x);
    var y = point.yaxis._offset + point.yaxis.d2p(point.y);
    var size = markerSize(commit.lines);

    ring.style.left = x + 'px';
    ring.style.top = y + 'px';
    ring.style.width = ring.style.height = (size + 10) + 'px';
    ring.hidden = false;

    fillTip(commit);
    tip.hidden = false;
    var card = tip.getBoundingClientRect();
    var gap = size / 2 + 14;
    var left = frame.left + x + gap;
    if (left + card.width > window.innerWidth - 8) {
      left = frame.left + x - gap - card.width;  // no room on the right: place it left of the commit
    }
    var top = Math.min(Math.max(frame.top + y - 28, 8), window.innerHeight - card.height - 8);
    tip.style.left = Math.max(left, 8) + 'px';
    tip.style.top = Math.max(top, 8) + 'px';
  }

  function hideTip() {
    window.clearTimeout(tipTimer);
    // a short grace period avoids flicker when the pointer crosses from one commit to the next
    tipTimer = window.setTimeout(function () {
      tip.hidden = true;
      ring.hidden = true;
    }, 60);
  }

  function wireHoverCard() {
    timeline.on('plotly_hover', function (event) {
      var point = event.points[0];
      var repo = repos[point.curveNumber];
      if (repo && repo.commits[point.pointNumber]) {
        showTip(repo.commits[point.pointNumber], point);
      }
    });
    timeline.on('plotly_unhover', hideTip);
    window.addEventListener('scroll', hideTip, { passive: true });
  }

  // ---------------------------------------------------------------------------------------------
  // Live coordinates: hairlines through the pointer, labelled with its date and its time of day
  // ---------------------------------------------------------------------------------------------
  var crosshair = document.getElementById('crosshair');

  // Where a pointer position lies on the two axes, or null outside the plotting area
  function coordinatesAt(clientX, clientY) {
    var layout = timeline._fullLayout;
    if (!layout || !layout.xaxis || !layout.yaxis) {
      return null;
    }
    var frame = timeline.getBoundingClientRect();
    var xaxis = layout.xaxis;
    var yaxis = layout.yaxis;
    var x = clientX - frame.left - xaxis._offset;
    var y = clientY - frame.top - yaxis._offset;
    if (x < 0 || y < 0 || x > xaxis._length || y > yaxis._length) {
      return null;
    }
    var categories = yaxis._categories || [];
    var position = Math.min(Math.max(Math.round(yaxis.p2c(y)), 0), categories.length - 1);
    var when = fromMs(xaxis.p2c(x));
    return {
      left: xaxis._offset + x,
      top: yaxis._offset + y,
      plot: { left: xaxis._offset, top: yaxis._offset, width: xaxis._length, height: yaxis._length },
      date: WEEKDAYS[weekdayOf(when)] + ', ' + MONTHS[+when.slice(5, 7) - 1] + ' ' + (+when.slice(8, 10)) +
        ' · ' + when.slice(11, 16),
      time: categories[position] || ''
    };
  }

  function drawCrosshair(clientX, clientY) {
    var at = coordinatesAt(clientX, clientY);
    crosshair.hidden = !at;
    if (!at) {
      return;
    }
    var vertical = document.getElementById('crosshair-x');
    var horizontal = document.getElementById('crosshair-y');
    var dateLabel = document.getElementById('crosshair-label-x');
    var timeLabel = document.getElementById('crosshair-label-y');
    vertical.style.left = at.left + 'px';
    vertical.style.top = at.plot.top + 'px';
    vertical.style.height = at.plot.height + 'px';
    horizontal.style.top = at.top + 'px';
    horizontal.style.left = at.plot.left + 'px';
    horizontal.style.width = at.plot.width + 'px';
    dateLabel.textContent = at.date;
    dateLabel.style.left = at.left + 'px';
    dateLabel.style.top = (at.plot.top + at.plot.height + 4) + 'px';
    timeLabel.textContent = at.time;
    timeLabel.style.left = (at.plot.left - 4) + 'px';
    timeLabel.style.top = at.top + 'px';
  }

  function wireCrosshair() {
    var wrap = timeline.parentNode;
    // browsers deliver at most one mousemove per frame, and drawing is a handful of style changes
    wrap.addEventListener('mousemove', function (event) { drawCrosshair(event.clientX, event.clientY); });
    wrap.addEventListener('mouseleave', function () { crosshair.hidden = true; });
  }

  // ---------------------------------------------------------------------------------------------
  // The selection: the dates visible in the timeline plus the repositories that are switched on.
  // Every number on the page describes the selection.
  // ---------------------------------------------------------------------------------------------
  function refreshSelection() {
    var from = state.range[0];
    var to = state.range[1];
    repos.forEach(function (repo) {
      var view = { count: 0, lines: 0, last: '' };
      repo.commits.forEach(function (commit) {
        if (commit.when >= from && commit.when <= to) {
          view.count += 1;
          view.lines += commit.lines;
          if (commit.when > view.last) {
            view.last = commit.when;
          }
        }
      });
      repo.inView = view;
    });
  }

  function median(values) {
    var sorted = values.slice().sort(function (a, b) { return a - b; });
    var middle = Math.floor(sorted.length / 2);
    return sorted.length % 2 ? sorted[middle] : Math.round((sorted[middle - 1] + sorted[middle]) / 2);
  }
  function clock(minutes) {
    return pad(Math.floor(minutes / 60)) + ':' + pad(minutes % 60);
  }

  function summarise() {
    var from = state.range[0];
    var to = state.range[1];
    var summary = {
      commits: 0, insertions: 0, deletions: 0, repos: 0, activeDays: 0, daysInView: 0,
      first: null, last: null, shown: 0, pending: 0
    };
    var days = {};
    var touched = {};
    commits.forEach(function (commit) {
      if (state.hidden[commit.repo.index] || commit.when < from || commit.when > to) {
        return;
      }
      summary.commits += 1;
      summary.insertions += commit.insertions;
      summary.deletions += commit.deletions;
      touched[commit.repo.index] = true;
      var day = commit.when.slice(0, 10);
      var minute = +commit.when.slice(11, 13) * 60 + +commit.when.slice(14, 16);
      if (!days[day]) {
        days[day] = { first: minute, last: minute };
      }
      days[day].first = Math.min(days[day].first, minute);
      days[day].last = Math.max(days[day].last, minute);
    });
    var active = Object.keys(days);
    summary.activeDays = active.length;
    summary.repos = Object.keys(touched).length;
    if (active.length) {
      summary.first = median(active.map(function (day) { return days[day].first; }));
      summary.last = median(active.map(function (day) { return days[day].last; }));
    }
    // Calendar days in view, not counting days outside the scanned period
    var periodEnd = toMs(meta.generated);
    var start = Math.max(toMs(from), periodEnd - meta.days * DAY);
    var end = Math.min(toMs(to), periodEnd);
    // a range that ends exactly at midnight does not reach into the next day
    summary.daysInView = end <= start ? 0 : Math.floor((end - 1000) / DAY) - Math.floor(start / DAY) + 1;
    repos.forEach(function (repo) {
      if (!state.hidden[repo.index]) {
        summary.shown += 1;
        summary.pending += repo.pending ? 1 : 0;
      }
    });
    return summary;
  }

  // ---------------------------------------------------------------------------------------------
  // Summary tiles and period buttons
  // ---------------------------------------------------------------------------------------------
  function setText(id, text) {
    document.getElementById(id).textContent = text;
  }

  function renderTiles() {
    var summary = summarise();
    var hiddenCount = repos.length - summary.shown;
    setText('tile-commits', formatNumber(summary.commits));
    setText('tile-commits-note', summary.activeDays
      ? (summary.commits / summary.activeDays).toFixed(1) + ' per active day'
      : 'none in view');
    setText('tile-days', summary.activeDays + ' of ' + summary.daysInView);
    setText('tile-repos', String(summary.repos));
    setText('tile-repos-note', 'of ' + summary.shown + (hiddenCount ? ' shown, ' + hiddenCount + ' hidden' : ' in this report'));
    setText('tile-lines', '+' + formatNumber(summary.insertions) + ' −' + formatNumber(summary.deletions));
    setText('tile-hours', summary.first === null ? '–' : clock(summary.first) + ' – ' + clock(summary.last));
    setText('tile-pending', summary.pending + ' of ' + summary.shown);
  }

  // ---------------------------------------------------------------------------------------------
  // Commits per day: the whole scanned period, with the visible window emphasised
  // ---------------------------------------------------------------------------------------------
  var daily = document.getElementById('daily');
  var periodDays = (function () {
    var days = [];
    var end = Math.floor(toMs(meta.generated) / DAY);
    var start = Math.floor((toMs(meta.generated) - meta.days * DAY) / DAY);
    for (var day = start; day <= end; day += 1) {
      days.push(fromMs(day * DAY).slice(0, 10));
    }
    return days;
  })();

  function dailyCounts() {
    var counts = {};
    commits.forEach(function (commit) {
      if (!state.hidden[commit.repo.index]) {
        var day = commit.when.slice(0, 10);
        counts[day] = (counts[day] || 0) + 1;
      }
    });
    return periodDays.map(function (day) { return counts[day] || 0; });
  }
  function dayInView(day) {
    return day + ' 23:59:59' >= state.range[0] && day + ' 00:00:00' < state.range[1];
  }
  function zoomToDay(day) {
    Plotly.relayout(timeline, { 'xaxis.range': [day + ' 00:00:00', fromMs(toMs(day) + DAY)] });
  }

  var dailyReady = false;
  function renderDaily() {
    var ink = token('--chart-ink');
    var surface = token('--chart-surface');
    var trace = {
      type: 'bar',
      // noon, so that a bar covers its own day on the date axis
      x: periodDays.map(function (day) { return day + ' 12:00:00'; }),
      y: dailyCounts(),
      marker: {
        color: periodDays.map(function (day) {
          return dayInView(day) ? token('--chart-bar') : token('--chart-bar-muted');
        })
      },
      hovertemplate: '%{x|%a, %b %d}<br><b>%{y}</b> commits<extra></extra>'
    };
    var layout = {
      autosize: true,
      showlegend: false,
      dragmode: false,
      bargap: 0.18,
      barcornerradius: 3,
      margin: { l: 34, r: 6, t: 6, b: 26 },
      font: { color: ink, size: 11 },
      paper_bgcolor: surface,
      plot_bgcolor: surface,
      hovermode: 'closest',
      hoverlabel: {
        bgcolor: token('--chart-hover-surface'),
        bordercolor: token('--chart-hover-border'),
        font: { color: token('--chart-hover-ink'), size: 12 }
      },
      xaxis: { type: 'date', tickformat: '%b %d', fixedrange: true, showgrid: false, ticks: '', linecolor: token('--chart-grid-x') },
      yaxis: { rangemode: 'tozero', fixedrange: true, gridcolor: token('--chart-grid-y'), zeroline: false, ticks: '', nticks: 5 }
    };
    Plotly.react(daily, [trace], layout, { displayModeBar: false });
    if (!dailyReady) {
      dailyReady = true;
      daily.on('plotly_click', function (event) {
        zoomToDay(event.points[0].x.slice(0, 10));
      });
    }
  }

  // ---------------------------------------------------------------------------------------------
  // Weekday by hour: when in the week the commits of the selection happen
  // ---------------------------------------------------------------------------------------------
  var WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  var heatmap = document.getElementById('heatmap');
  var heatCells = [];

  function weekdayOf(when) {
    return (new Date(toMs(when.slice(0, 10))).getUTCDay() + 6) % 7;  // Monday first
  }

  function buildHeatmap() {
    var head = element('tr');
    head.appendChild(element('th'));
    for (var hour = meta.startHour; hour <= meta.endHour; hour += 1) {
      var label = element('th', '', pad(hour));
      label.scope = 'col';
      head.appendChild(label);
    }
    var thead = element('thead');
    thead.appendChild(head);
    heatmap.appendChild(thead);
    var body = element('tbody');
    WEEKDAYS.forEach(function (weekday) {
      var row = element('tr');
      var name = element('th', '', weekday);
      name.scope = 'row';
      row.appendChild(name);
      var cells = [];
      for (var hour = meta.startHour; hour <= meta.endHour; hour += 1) {
        var cell = element('td');
        cell.appendChild(element('span', 'sr-only'));
        row.appendChild(cell);
        cells.push(cell);
      }
      heatCells.push(cells);
      body.appendChild(row);
    });
    heatmap.appendChild(body);
  }

  function heatCounts() {
    var hours = meta.endHour - meta.startHour + 1;
    var counts = WEEKDAYS.map(function () {
      return Array.apply(null, Array(hours)).map(function () { return 0; });
    });
    commits.forEach(function (commit) {
      if (state.hidden[commit.repo.index] || commit.when < state.range[0] || commit.when > state.range[1]) {
        return;
      }
      var hour = +commit.when.slice(11, 13) - meta.startHour;
      if (hour >= 0 && hour < hours) {
        counts[weekdayOf(commit.when)][hour] += 1;
      }
    });
    return counts;
  }

  function renderHeatmap() {
    var counts = heatCounts();
    var busiest = { count: 0, weekday: 0, hour: 0 };
    counts.forEach(function (row, weekday) {
      row.forEach(function (count, hour) {
        if (count > busiest.count) {
          busiest = { count: count, weekday: weekday, hour: hour };
        }
      });
    });
    counts.forEach(function (row, weekday) {
      row.forEach(function (count, index) {
        var cell = heatCells[weekday][index];
        var hour = meta.startHour + index;
        var text = WEEKDAYS[weekday] + ' ' + pad(hour) + ':00–' + pad((hour + 1) % 24) + ':00: ' + plural(count, 'commit');
        // seven steps relative to the busiest hour; an empty hour keeps the neutral cell
        var level = count === 0 ? 0 : Math.max(1, Math.ceil(count / busiest.count * 7));
        cell.className = level ? 'heat-' + level : '';
        cell.title = text;
        cell.firstChild.textContent = text;
      });
    });
    setText('heatmap-note', busiest.count
      ? 'Busiest: ' + WEEKDAYS[busiest.weekday] + ' ' + pad(meta.startHour + busiest.hour) + ':00, ' + plural(busiest.count, 'commit')
      : 'No commits in view');
  }

  // ---------------------------------------------------------------------------------------------
  // Commit list: the commits of the selection as a table, newest first
  // ---------------------------------------------------------------------------------------------
  var PAGE_SIZE = 100;
  var commitRows = document.getElementById('commit-rows');
  var commitSearch = document.getElementById('commit-search');
  var commitMore = document.getElementById('commit-more');
  var listed = PAGE_SIZE;

  function longDateTime(when) {
    var year = when.slice(0, 4) === meta.generated.slice(0, 4) ? '' : ' ' + when.slice(0, 4);
    return WEEKDAYS[weekdayOf(when)] + ', ' + MONTHS[+when.slice(5, 7) - 1] + ' ' + (+when.slice(8, 10)) + year +
      ' · ' + when.slice(11, 16);
  }
  function subjectOf(commit) {
    return collapse(commit.message.split('\n')[0]);
  }
  function matchingCommits() {
    var query = state.query;
    var result = [];
    for (var i = commits.length - 1; i >= 0; i -= 1) {  // stored oldest first, listed newest first
      var commit = commits[i];
      if (state.hidden[commit.repo.index] || commit.when < state.range[0] || commit.when > state.range[1]) {
        continue;
      }
      var haystack = [commit.message, commit.repo.label, commit.branches, commit.committer, commit.hash].join('\n');
      if (!query || haystack.toLowerCase().indexOf(query) >= 0) {
        result.push(commit);
      }
    }
    return result;
  }

  function buildCommitRow(commit) {
    var row = element('tr');
    row.appendChild(element('td', 'when', longDateTime(commit.when)));

    var repoCell = element('td');
    var repo = element('span', 'repo');
    repo.appendChild(swatch(commit.repo));
    var label = element('span');
    label.appendChild(element('span', 'repo-folder', commit.repo.folder + '/'));
    label.appendChild(element('span', 'repo-name', commit.repo.name));
    repo.appendChild(label);
    repoCell.appendChild(repo);
    row.appendChild(repoCell);

    var branch = element('td', 'branch', commit.branches);
    branch.title = commit.branches;
    row.appendChild(branch);

    var message = element('td', 'message', subjectOf(commit));
    message.title = commit.message;
    row.appendChild(message);

    row.appendChild(element('td', 'numeric', commit.merge
      ? 'merge'
      : '+' + formatNumber(commit.insertions) + ' −' + formatNumber(commit.deletions)));

    var hashCell = element('td');
    var hash = element('button', 'hash-button', commit.hash.slice(0, 8));
    hash.type = 'button';
    hash.title = 'Copy the full hash';
    hash.setAttribute('data-hash', commit.hash);
    hashCell.appendChild(hash);
    row.appendChild(hashCell);
    return row;
  }

  function renderCommitList() {
    var matching = matchingCommits();
    var shown = matching.slice(0, listed);
    var fragment = document.createDocumentFragment();
    shown.forEach(function (commit) { fragment.appendChild(buildCommitRow(commit)); });
    commitRows.textContent = '';
    commitRows.appendChild(fragment);
    setText('commit-count', shown.length === matching.length
      ? formatNumber(matching.length)
      : formatNumber(shown.length) + ' of ' + formatNumber(matching.length));
    document.getElementById('commit-empty').hidden = matching.length > 0;
    commitMore.hidden = shown.length === matching.length;
    commitMore.textContent = 'Show ' + Math.min(PAGE_SIZE, matching.length - shown.length) + ' more';
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise(function (resolve, reject) {
      var field = element('textarea');
      field.value = text;
      field.className = 'sr-only';
      document.body.appendChild(field);
      field.select();
      var copied = document.execCommand('copy');
      document.body.removeChild(field);
      (copied ? resolve : reject)();
    });
  }

  function wireCommitList() {
    commitSearch.value = state.query;
    commitSearch.addEventListener('input', function () {
      state.query = commitSearch.value.trim().toLowerCase();
      listed = PAGE_SIZE;
      renderCommitList();
      if ('dump' in options) {
        writeDump();
      }
    });
    commitMore.addEventListener('click', function () {
      listed += PAGE_SIZE;
      renderCommitList();
      if ('dump' in options) {
        writeDump();
      }
    });
    commitRows.addEventListener('click', function (event) {
      var button = event.target.closest ? event.target.closest('.hash-button') : null;
      if (!button) {
        return;
      }
      var hash = button.getAttribute('data-hash');
      copyText(hash).then(function () {
        button.textContent = 'copied';
      }, function () {
        button.textContent = hash;  // copying is not allowed here: show the full hash to select by hand
      }).then(function () {
        window.setTimeout(function () { button.textContent = hash.slice(0, 8); }, 1500);
      });
    });
  }

  var presetButtons = [];
  function buildPresets() {
    var holder = document.getElementById('presets');
    PRESETS.forEach(function (preset) {
      var button = element('button', '', preset === 'all' ? 'All' : preset + ' days');
      button.type = 'button';
      button.addEventListener('click', function () {
        // the chart reports the new range back, which updates everything else
        Plotly.relayout(timeline, { 'xaxis.range': presetRange(preset) });
      });
      holder.appendChild(button);
      presetButtons.push({ preset: preset, button: button });
    });
  }
  function renderPresets() {
    var active = activePreset();
    presetButtons.forEach(function (entry) {
      entry.button.setAttribute('aria-pressed', entry.preset === active ? 'true' : 'false');
    });
  }

  // ---------------------------------------------------------------------------------------------
  // Repository list (replaces the chart's legend)
  // ---------------------------------------------------------------------------------------------
  var repoList = document.getElementById('repo-list');
  var sortSelect = document.getElementById('repo-sort');
  var showAllButton = document.getElementById('show-all');
  var rows = [];

  function byLabel(a, b) {
    return a.label.localeCompare(b.label, 'en', { numeric: true, sensitivity: 'base' }) || a.index - b.index;
  }
  function byRecent(a, b) {
    // latest commit in view first; repositories without one follow, most recently active first
    if (a.inView.last !== b.inView.last) {
      return a.inView.last < b.inView.last ? 1 : -1;
    }
    if (a.total.last !== b.total.last) {
      return a.total.last < b.total.last ? 1 : -1;
    }
    return byLabel(a, b);
  }
  var COMPARE = {
    recent: byRecent,
    name: byLabel,
    commits: function (a, b) {
      return b.inView.count - a.inView.count || b.total.count - a.total.count || byLabel(a, b);
    },
    lines: function (a, b) {
      return b.inView.lines - a.inView.lines || b.total.lines - a.total.lines || byLabel(a, b);
    },
    pending: function (a, b) {
      return (b.pending ? 1 : 0) - (a.pending ? 1 : 0) || byRecent(a, b);
    }
  };

  // The same shapes Plotly draws, so a row can be matched to its markers at a glance
  function swatch(repo) {
    var svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('class', 'repo-swatch');
    svg.setAttribute('viewBox', '0 0 16 16');
    svg.setAttribute('aria-hidden', 'true');
    var shapes = {
      'circle': ['circle', { cx: 8, cy: 8, r: 5.5 }],
      'square': ['rect', { x: 2.75, y: 2.75, width: 10.5, height: 10.5 }],
      'diamond': ['path', { d: 'M8 1.5 14.5 8 8 14.5 1.5 8Z' }],
      'cross': ['path', { d: 'M6 2h4v4h4v4h-4v4H6v-4H2V6h4Z' }],
      'x': ['path', { d: 'M6 2h4v4h4v4h-4v4H6v-4H2V6h4Z', transform: 'rotate(45 8 8)' }],
      'triangle-up': ['path', { d: 'M8 2 14.5 13.5h-13Z' }]
    };
    var shape = shapes[repoSymbol(repo)];
    var mark = document.createElementNS(SVG_NS, shape[0]);
    Object.keys(shape[1]).forEach(function (name) {
      mark.setAttribute(name, shape[1][name]);
    });
    mark.setAttribute('fill', repoColour(repo));
    mark.setAttribute('fill-opacity', markerOpacity());
    mark.setAttribute('stroke', token('--chart-outline'));
    mark.setAttribute('stroke-opacity', markerOpacity());
    mark.setAttribute('stroke-width', '1.25');
    svg.appendChild(mark);
    return svg;
  }

  function buildRow(repo) {
    var item = element('li');
    var button = element('button', 'repo-row');
    button.type = 'button';
    button.setAttribute('data-index', String(repo.index));

    var text = element('span', 'repo-text');
    text.appendChild(element('span', 'repo-folder', repo.folder + '/'));
    text.appendChild(element('span', 'repo-name', repo.name));
    var shown = repo.branches.slice(0, 3).join(', ') + (repo.branches.length > 3 ? ', +' + (repo.branches.length - 3) : '');
    text.appendChild(document.createTextNode(' '));
    text.appendChild(element('span', 'repo-branches', '(' + shown + ')'));

    var side = element('span', 'repo-side');
    if (repo.pending) {
      var badge = element('span', 'badge', 'pending');
      badge.title = 'Uncommitted changes or unpushed commits';
      side.appendChild(badge);
    }
    var count = element('span', 'repo-commit-count');
    side.appendChild(count);

    var mark = swatch(repo);
    button.appendChild(mark);
    button.appendChild(text);
    button.appendChild(side);
    item.appendChild(button);
    return { repo: repo, item: item, button: button, count: count, swatch: mark };
  }

  function renderRepoList() {
    var ordered = repos.slice().sort(COMPARE[state.sort]);
    ordered.forEach(function (repo) {
      var row = rows[repo.index];
      var hidden = !!state.hidden[repo.index];
      row.button.classList.toggle('is-hidden', hidden);
      row.button.classList.toggle('is-quiet', repo.inView.count === 0);
      row.button.classList.toggle('is-highlighted', state.highlight === repo.index);
      row.button.setAttribute('aria-pressed', hidden ? 'false' : 'true');
      row.count.textContent = formatNumber(repo.inView.count);
      row.button.title =
        repo.label + ' (' + repo.branches.join(', ') + ')\n' +
        plural(repo.inView.count, 'commit') + ' in view, ' + formatNumber(repo.total.count) + ' in the whole period\n' +
        'Last commit: ' + shortDateTime(repo.total.last) +
        (repo.pending ? '\nHas uncommitted changes or unpushed commits' : '') +
        (hidden ? '\nHidden' : '');
    });
    var outOfOrder = ordered.some(function (repo, position) {
      return repoList.children[position] !== rows[repo.index].item;
    });
    if (outOfOrder) {
      var focused = document.activeElement;
      // appending an existing row moves it, so appending all rows in order sorts the list
      ordered.forEach(function (repo) { repoList.appendChild(rows[repo.index].item); });
      if (focused && repoList.contains(focused)) {
        focused.focus();
      }
    }
    var hiddenCount = Object.keys(state.hidden).length;
    document.getElementById('repo-count').textContent =
      hiddenCount ? (repos.length - hiddenCount) + ' of ' + repos.length : String(repos.length);
    showAllButton.hidden = hiddenCount === 0;
  }

  function rowIndex(event) {
    var button = event.target.closest ? event.target.closest('.repo-row') : null;
    return button ? +button.getAttribute('data-index') : null;
  }

  function setHidden(hidden) {
    state.hidden = hidden;
    applyVisibility();
    render();
  }
  function toggleRepo(index) {
    var hidden = Object.assign({}, state.hidden);
    if (hidden[index]) {
      delete hidden[index];
    } else {
      hidden[index] = true;
    }
    setHidden(hidden);
  }
  function isolateRepo(index) {
    var onlyThisOne = !state.hidden[index] && Object.keys(state.hidden).length === repos.length - 1;
    var hidden = {};
    if (!onlyThisOne) {
      repos.forEach(function (repo) {
        if (repo.index !== index) {
          hidden[repo.index] = true;
        }
      });
    }
    setHidden(hidden);
  }

  var highlightTimer = null;
  function setHighlight(index) {
    window.clearTimeout(highlightTimer);
    // a short pause, so moving the pointer across the list does not flash every repository
    highlightTimer = window.setTimeout(function () {
      if (state.highlight !== index) {
        state.highlight = index;
        applyHighlight();
        rows.forEach(function (row) {
          row.button.classList.toggle('is-highlighted', index === row.repo.index);
        });
      }
    }, index === null ? 0 : 80);
  }

  function wireRepoList() {
    repoList.addEventListener('click', function (event) {
      var index = rowIndex(event);
      if (index !== null) {
        toggleRepo(index);
      }
    });
    // A double click arrives after two clicks that cancel each other out
    repoList.addEventListener('dblclick', function (event) {
      var index = rowIndex(event);
      if (index !== null) {
        isolateRepo(index);
      }
    });
    repoList.addEventListener('pointerover', function (event) {
      var index = rowIndex(event);
      if (index !== null) {
        setHighlight(index);
      }
    });
    repoList.addEventListener('pointerleave', function () { setHighlight(null); });
    repoList.addEventListener('focusin', function (event) {
      var index = rowIndex(event);
      if (index !== null) {
        setHighlight(index);
      }
    });
    repoList.addEventListener('focusout', function () { setHighlight(null); });
    sortSelect.addEventListener('change', function () {
      state.sort = sortSelect.value;
      writePreference('sort', state.sort);
      render();
    });
    showAllButton.addEventListener('click', function () { setHidden({}); });
  }

  // ---------------------------------------------------------------------------------------------
  // Divider between the timeline and the repository list
  // ---------------------------------------------------------------------------------------------
  var workspace = document.querySelector('.workspace');
  var splitter = document.getElementById('splitter');
  var PANEL_MIN = 220;
  var panelWidth = 340;

  function panelMax() {
    // the timeline keeps at least 420 pixels
    return Math.max(PANEL_MIN, Math.min(900, workspace.clientWidth - 12 - 420));
  }
  function setPanelWidth(width) {
    panelWidth = Math.round(Math.min(Math.max(width, PANEL_MIN), panelMax()));
    workspace.style.setProperty('--panel-width', panelWidth + 'px');
    splitter.setAttribute('aria-valuemin', String(PANEL_MIN));
    splitter.setAttribute('aria-valuemax', String(panelMax()));
    splitter.setAttribute('aria-valuenow', String(panelWidth));
    if (timeline.data) {
      Plotly.Plots.resize(timeline);  // the timeline takes the room that is left
    }
  }
  // Wide enough for the longest "folder/repo (branches)" to fit on its line, within reason
  function fittedPanelWidth() {
    var widest = 0;
    rows.forEach(function (row) {
      var text = row.button.querySelector('.repo-text');
      var side = row.button.querySelector('.repo-side');
      // from the start of the first part to the end of the last: the width the label needs,
      // whatever room it currently has
      var needed = text.lastElementChild.getBoundingClientRect().right - text.firstElementChild.getBoundingClientRect().left;
      widest = Math.max(widest, Math.ceil(needed) + side.offsetWidth);
    });
    // plus marker, gaps, the paddings of row and panel, and room for a scrollbar
    return Math.min(widest + 82, Math.round(workspace.clientWidth * 0.4), 560);
  }

  function wireSplitter() {
    setPanelWidth(+options.panel || +readPreference('panel') || fittedPanelWidth());
    var dragging = false;
    function finish() {
      if (dragging) {
        dragging = false;
        splitter.classList.remove('is-dragging');
        writePreference('panel', String(panelWidth));
      }
    }
    splitter.addEventListener('pointerdown', function (event) {
      dragging = true;
      splitter.classList.add('is-dragging');
      splitter.setPointerCapture(event.pointerId);
      event.preventDefault();
    });
    splitter.addEventListener('pointermove', function (event) {
      if (dragging) {
        // the list ends at the right edge of the workspace; the divider is 12 pixels wide
        setPanelWidth(workspace.getBoundingClientRect().right - event.clientX - 6);
      }
    });
    splitter.addEventListener('pointerup', finish);
    splitter.addEventListener('pointercancel', finish);
    splitter.addEventListener('keydown', function (event) {
      var target = { ArrowLeft: panelWidth + 24, ArrowRight: panelWidth - 24, Home: panelMax(), End: PANEL_MIN }[event.key];
      if (target !== undefined) {
        setPanelWidth(target);
        writePreference('panel', String(panelWidth));
        event.preventDefault();
      }
    });
    // back to the width that fits the names
    splitter.addEventListener('dblclick', function () {
      writePreference('panel', '');
      setPanelWidth(fittedPanelWidth());
    });
    window.addEventListener('resize', function () { setPanelWidth(panelWidth); });
  }

  // ---------------------------------------------------------------------------------------------
  // Theme switch. Colours that were handed to Plotly as values have to be handed over again.
  // ---------------------------------------------------------------------------------------------
  var themeButtons = Array.prototype.slice.call(document.querySelectorAll('[data-theme-choice]'));

  function renderThemeButtons() {
    themeButtons.forEach(function (button) {
      button.setAttribute('aria-pressed', button.getAttribute('data-theme-choice') === state.theme ? 'true' : 'false');
    });
  }

  function redrawForTheme() {
    if (!timeline.data) {
      return;  // nothing drawn yet: the first drawing uses the right colours anyway
    }
    rows.forEach(function (row) {
      var fresh = swatch(row.repo);
      row.button.replaceChild(fresh, row.swatch);
      row.swatch = fresh;
    });
    tip.hidden = true;
    ring.hidden = true;
    Plotly.react(timeline, buildTraces(), buildLayout()).then(function () {
      if (state.highlight !== null) {
        applyHighlight();
      }
      render();
    });
  }

  function chooseTheme(theme) {
    state.theme = theme;
    writePreference('theme', theme);
    markTheme();
    renderThemeButtons();
    redrawForTheme();
  }

  function wireThemes() {
    renderThemeButtons();
    themeButtons.forEach(function (button) {
      button.addEventListener('click', function () {
        chooseTheme(button.getAttribute('data-theme-choice'));
      });
    });
    if (systemDark) {
      var follow = function () {
        if (state.theme === 'auto') {
          redrawForTheme();
        }
      };
      if (systemDark.addEventListener) {
        systemDark.addEventListener('change', follow);
      } else if (systemDark.addListener) {
        systemDark.addListener(follow);  // older Safari
      }
    }
  }

  // ---------------------------------------------------------------------------------------------
  // Header
  // ---------------------------------------------------------------------------------------------
  function describePeriod() {
    var text = 'last ' + plural(meta.days, 'day');
    if (meta.demo) {
      text += ' · sample data';
    }
    document.getElementById('subtitle').textContent = text;
  }

  // ---------------------------------------------------------------------------------------------
  // Drawing
  // ---------------------------------------------------------------------------------------------
  function render() {
    refreshSelection();
    renderPresets();
    renderTiles();
    renderRepoList();
    renderDaily();
    renderHeatmap();
    listed = PAGE_SIZE;
    renderCommitList();
    if ('dump' in options) {
      writeDump();
    }
  }

  // Charts follow the size of their container, whatever changes it (window, divider, fonts)
  function followSize(chart) {
    if (!window.ResizeObserver) {
      window.addEventListener('resize', function () { Plotly.Plots.resize(chart); });
      return;
    }
    // observers already report at most once per frame
    new ResizeObserver(function () { Plotly.Plots.resize(chart); }).observe(chart);
  }

  // The range slider reports every animation frame while it is dragged; one update per frame is enough
  var updateQueued = false;
  function onRangeChange() {
    if (updateQueued) {
      return;
    }
    updateQueued = true;
    window.requestAnimationFrame(function () {
      updateQueued = false;
      var range = visibleRange();
      // zooming or resizing changes how densely the axis can be labelled
      var steps = axisSteps(range, timeline._fullLayout.xaxis._length);
      if (steps.hours !== state.steps.hours || steps.days !== state.steps.days) {
        state.steps = steps;
        Plotly.relayout(timeline, axisSettings(steps));
      }
      if (range[0] !== state.range[0] || range[1] !== state.range[1]) {
        state.range = range;
        render();
      }
    });
  }

  // "dump" in the address makes the page describe what it drew, for automated checks
  function writeDump() {
    var summary = {
      traces: timeline.data.slice(0, repos.length).map(function (trace, index) {
        return {
          name: trace.name,
          x: trace.x,
          y: trace.y,
          size: trace.marker.size,
          symbol: trace.marker.symbol,
          colour: trace.marker.color,
          hoverinfo: trace.hoverinfo,
          tips: repos[index].commits.map(tipFacts),
          visible: trace.visible === undefined ? true : trace.visible,
          opacity: trace.opacity === undefined ? 1 : trace.opacity
        };
      }),
      tip: {
        hidden: tip.hidden,
        text: Array.prototype.map.call(tip.querySelectorAll('.tip-repo, .tip-subject, .tip-body, dt, dd'), function (node) {
          return node.textContent;
        }),
        elements: tip.querySelectorAll('*').length,
        blocks: Array.prototype.map.call(tip.querySelectorAll('.diffstat i'), function (node) { return node.className; }),
        box: tip.hidden ? null : [tip.getBoundingClientRect().left, tip.getBoundingClientRect().top,
          tip.getBoundingClientRect().right, tip.getBoundingClientRect().bottom],
        ring: ring.hidden ? null : [parseFloat(ring.style.left), parseFloat(ring.style.top), parseFloat(ring.style.width)],
        viewport: [window.innerWidth, window.innerHeight]
      },
      yrange: timeline._fullLayout.yaxis.range,
      theme: {
        choice: state.theme,
        active: activeTheme(),
        attribute: root.getAttribute('data-theme'),
        pressed: themeButtons.filter(function (button) { return button.getAttribute('aria-pressed') === 'true'; })
          .map(function (button) { return button.textContent; }),
        page: getComputedStyle(document.body).backgroundColor,
        ink: getComputedStyle(document.body).color,
        chart: timeline.layout.paper_bgcolor,
        outline: timeline.data[0].marker.line.color,
        swatches: rows.map(function (row) { return row.swatch.firstChild.getAttribute('fill'); }),
        bar: token('--chart-bar'),
        bars: daily.data[0].marker.color.filter(function (colour) { return colour === token('--chart-bar'); }).length
      },
      panel: {
        width: panelWidth,
        actual: document.querySelector('.repo-panel').getBoundingClientRect().width,
        fitted: fittedPanelWidth(),
        max: panelMax(),
        workspace: workspace.clientWidth,
        chart: timeline.getBoundingClientRect().width,
        svg: timeline.querySelector('.main-svg').getBoundingClientRect().width,
        rowHeights: rows.map(function (row) { return row.button.offsetHeight; }),
        cutOff: rows.filter(function (row) {
          var text = row.button.querySelector('.repo-text');
          return text.scrollWidth > text.clientWidth;
        }).length
      },
      steps: state.steps,
      axis: {
        dayStep: timeline.layout.xaxis.dtick / DAY,
        dayLabels: timeline.layout.xaxis.ticklabelmode,
        hourStep: timeline.layout.xaxis2.dtick / HOUR,
        hoursShown: timeline.layout.xaxis2.showticklabels,
        sameRange: JSON.stringify(timeline._fullLayout.xaxis2.range) === JSON.stringify(timeline._fullLayout.xaxis.range)
      },
      crosshair: {
        hidden: crosshair.hidden,
        date: document.getElementById('crosshair-label-x').textContent,
        time: document.getElementById('crosshair-label-y').textContent
      },
      plot: (function () {
        var layout = timeline._fullLayout;
        return { left: layout.xaxis._offset, top: layout.yaxis._offset, width: layout.xaxis._length, height: layout.yaxis._length };
      })(),
      range: state.range,
      categories: timeline.layout.yaxis.categoryarray.length,
      tickvals: timeline.layout.yaxis.tickvals,
      showlegend: timeline.layout.showlegend,
      sort: state.sort,
      preset: activePreset(),
      presets: presetButtons.map(function (entry) { return entry.button.textContent; }),
      tiles: ['commits', 'commits-note', 'days', 'repos', 'repos-note', 'lines', 'hours', 'pending'].reduce(
        function (tiles, name) {
          tiles[name] = document.getElementById('tile-' + name).textContent;
          return tiles;
        }, {}),
      hidden: Object.keys(state.hidden).map(Number).sort(function (a, b) { return a - b; }),
      daily: {
        days: periodDays,
        counts: daily.data[0].y,
        emphasised: daily.data[0].marker.color.map(function (colour) { return colour === token('--chart-bar'); })
      },
      heat: {
        counts: heatCounts(),
        levels: heatCells.map(function (cells) {
          return cells.map(function (cell) { return +(cell.className.replace('heat-', '') || 0); });
        }),
        note: document.getElementById('heatmap-note').textContent,
        firstCell: heatCells[0][0].title
      },
      list: {
        query: state.query,
        count: document.getElementById('commit-count').textContent,
        shown: commitRows.children.length,
        moreHidden: commitMore.hidden,
        more: commitMore.textContent,
        emptyHidden: document.getElementById('commit-empty').hidden,
        rows: Array.prototype.slice.call(commitRows.children, 0, 3).map(function (row) {
          return Array.prototype.map.call(row.children, function (cell) { return cell.textContent; });
        }),
        hashes: Array.prototype.map.call(commitRows.querySelectorAll('.hash-button'), function (button) {
          return button.getAttribute('data-hash');
        })
      },
      rows: Array.prototype.map.call(repoList.querySelectorAll('.repo-row'), function (button) {
        return {
          index: +button.getAttribute('data-index'),
          text: button.querySelector('.repo-text').textContent,
          count: button.querySelector('.repo-commit-count').textContent,
          pending: !!button.querySelector('.badge'),
          pressed: button.getAttribute('aria-pressed')
        };
      })
    };
    var holder = document.getElementById('dump') || document.createElement('script');
    holder.id = 'dump';
    holder.type = 'application/json';
    holder.textContent = JSON.stringify(summary).replace(/</g, '\\u003c');
    document.body.appendChild(holder);
  }

  function readInitialState() {
    var sort = options.sort || readPreference('sort');
    if (SORTS.indexOf(sort) >= 0) {
      state.sort = sort;
    }
    sortSelect.value = state.sort;
    if (options.only !== undefined && repos[+options.only]) {
      repos.forEach(function (repo) {
        if (repo.index !== +options.only) {
          state.hidden[repo.index] = true;
        }
      });
    } else if (options.hide) {
      options.hide.split(',').forEach(function (value) {
        if (repos[+value]) {
          state.hidden[+value] = true;
        }
      });
    }
    if (options.highlight !== undefined && repos[+options.highlight]) {
      state.highlight = +options.highlight;
    }
    if (options.q) {
      state.query = options.q.trim().toLowerCase();
    }
    var theme = options.theme || readPreference('theme');
    if (theme === 'light' || theme === 'dark' || theme === 'auto') {
      state.theme = theme;
    }
    markTheme();
    if (+options.height > 0) {
      // a fixed chart height, for screenshots that must not depend on the window
      root.style.setProperty('--timeline-height', +options.height + 'px');
    }
  }

  // A real mouse event on the chart's own pointer layer, at a position given relative to the chart
  function movePointer(x, y) {
    var frame = timeline.getBoundingClientRect();
    timeline.querySelector('.nsewdrag').dispatchEvent(new MouseEvent('mousemove', {
      bubbles: true,
      clientX: frame.left + x,
      clientY: frame.top + y
    }));
  }

  // "act" in the address replays interactions (act=click:3;sort:name;preset:all), for automated checks
  function replayActions() {
    (options.act || '').split(';').filter(Boolean).forEach(function (action) {
      var kind = action.split(':')[0];
      var value = action.split(':')[1];
      if (kind === 'click') {
        rows[+value].button.click();
      } else if (kind === 'dblclick') {
        rows[+value].button.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
      } else if (kind === 'sort') {
        sortSelect.value = value;
        sortSelect.dispatchEvent(new Event('change'));
      } else if (kind === 'preset') {
        presetButtons.filter(function (entry) { return String(entry.preset) === value; })[0].button.click();
      } else if (kind === 'showall') {
        showAllButton.click();
      } else if (kind === 'day') {
        zoomToDay(value);
      } else if (kind === 'search') {
        commitSearch.value = value;
        commitSearch.dispatchEvent(new Event('input'));
      } else if (kind === 'more') {
        commitMore.click();
      } else if (kind === 'theme') {
        themeButtons.filter(function (button) { return button.getAttribute('data-theme-choice') === value; })[0].click();
      } else if (kind === 'key') {
        splitter.dispatchEvent(new KeyboardEvent('keydown', { key: value, bubbles: true }));
      } else if (kind === 'fit') {
        splitter.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
      } else if (kind === 'hover') {
        // hover:<repository>:<commit> points at one commit, as the pointer would (negative: from the end)
        var commitIndex = +action.split(':')[2];
        if (commitIndex < 0) {
          commitIndex += repos[+value].commits.length;
        }
        var target = repos[+value].commits[commitIndex];
        var axes = timeline._fullLayout;
        movePointer(
          axes.xaxis._offset + axes.xaxis.d2p(target.when),
          axes.yaxis._offset + axes.yaxis.d2p(target.when.slice(11, 16))
        );
      } else if (kind === 'move') {
        // move:<x>:<y> moves the pointer to a position inside the plot, given as fractions of its size
        var layout = timeline._fullLayout;
        movePointer(
          layout.xaxis._offset + layout.xaxis._length * +value,
          layout.yaxis._offset + layout.yaxis._length * +action.split(':')[2]
        );
      }
    });
  }

  readInitialState();
  describePeriod();
  buildPresets();
  buildHeatmap();
  rows = repos.map(buildRow);
  rows.forEach(function (row) { repoList.appendChild(row.item); });
  wireRepoList();
  wireSplitter();  // before the chart is drawn, so that it is drawn at its final width
  wireCommitList();
  wireThemes();
  Plotly.newPlot(timeline, buildTraces(), buildLayout(), { displaylogo: false }).then(function () {
    state.range = visibleRange();
    if (state.highlight !== null) {
      applyHighlight();
    }
    timeline.on('plotly_relayout', onRangeChange);
    wireHoverCard();
    wireCrosshair();
    render();
    followSize(timeline);
    followSize(daily);
    if (options.act) {
      // after the charts have settled into their containers, which would cancel a replayed hover
      window.setTimeout(function () {
        replayActions();
        if ('dump' in options) {
          window.setTimeout(writeDump, 400);
        }
      }, 200);
    }
    root.setAttribute('data-ready', '1');
  });
})();
