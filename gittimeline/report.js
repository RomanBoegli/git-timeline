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
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var SYMBOLS = ['circle', 'square', 'diamond', 'cross', 'x', 'triangle-up'];
  // 8 hues in 3 tones. A repository keeps its slot between runs, so slot order must never change.
  var PALETTE = {
    light: [
      '#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948',
      '#03478f', '#a73b04', '#00764f', '#a97204', '#aa4c71', '#014b01', '#381b95', '#a10f1c',
      '#7eace8', '#feb397', '#92d9b6', '#fece8c', '#fec3d6', '#71ad6c', '#918fe3', '#fb9992'
    ]
  };
  var MARKER_OPACITY = 0.68;
  var DIMMED_OPACITY = 0.12;
  var SORTS = ['recent', 'name', 'commits', 'lines', 'pending'];

  // What the reader has chosen. "range" is the part of the timeline that is visible.
  var state = { hidden: {}, sort: 'recent', highlight: null, range: null, query: '' };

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
  function repoColour(repo) {
    var colours = PALETTE.light;
    return colours[repo.colour % colours.length];
  }
  function repoSymbol(repo) {
    return SYMBOLS[repo.folderIndex % SYMBOLS.length];
  }

  // ---------------------------------------------------------------------------------------------
  // Timeline
  // ---------------------------------------------------------------------------------------------
  var timeline = document.getElementById('timeline');
  var HOVER_TEMPLATE =
    '<b>%{customdata[0]}</b><br>' +
    'Branch: %{customdata[1]}<br>' +
    'Commit: %{customdata[2]}<br>' +
    'Committer: %{customdata[3]}<br>' +
    'When: %{x|%b %d, %Y} at %{y}<br>' +
    'Change: %{customdata[5]}<br>' +
    '<br>%{customdata[4]}' +
    '<extra></extra>';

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

  function buildTraces() {
    return repos.map(function (repo) {
      var title = escapeForPlotly(collapse(repoTitle(repo)));
      return {
        type: 'scatter',
        mode: 'markers',
        name: escapeForPlotly(repoTitle(repo) + ' (' + repo.branches.join(', ') + ')'),
        visible: !state.hidden[repo.index],
        // The full timestamp is used on purpose: within a day, commits drift to the right as time passes
        x: repo.commits.map(function (commit) { return commit.when; }),
        y: repo.commits.map(function (commit) { return commit.when.slice(11, 16); }),
        customdata: repo.commits.map(function (commit) {
          return [
            title,
            escapeForPlotly(collapse(commit.branches)),
            commit.hash.slice(0, 8),
            escapeForPlotly(truncate(collapse(commit.committer), 56)),
            escapeForPlotly(truncate(collapse(commit.message), 110)),
            changeText(commit)
          ];
        }),
        hovertemplate: HOVER_TEMPLATE,
        marker: {
          color: repoColour(repo),
          symbol: repoSymbol(repo),
          // The sizes are pixel diameters, independent of the other commits
          size: repo.commits.map(function (commit) { return markerSize(commit.lines); }),
          sizemode: 'diameter',
          sizeref: 1,
          opacity: MARKER_OPACITY,
          line: { color: token('--chart-outline'), width: 1.25 }
        }
      };
    });
  }

  function buildLayout() {
    var minutes = minuteCategories();
    var ink = token('--chart-ink');
    var surface = token('--chart-surface');
    return {
      autosize: true,
      showlegend: false,  // the repository list beside the chart takes its place
      margin: { l: 72, r: 28, t: 24, b: 8 },
      font: { color: ink },
      paper_bgcolor: surface,
      plot_bgcolor: surface,
      hovermode: 'closest',
      hoverlabel: {
        bgcolor: token('--chart-hover-surface'),
        bordercolor: token('--chart-hover-border'),
        align: 'left',
        font: { color: token('--chart-hover-ink'), size: 13, family: 'Arial, sans-serif' }
      },
      xaxis: {
        title: { text: 'Date', standoff: 15 },
        range: initialRange(),
        tickformat: '%b %d (%a)\n%Y',
        gridcolor: token('--chart-grid-x'),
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

  function applyVisibility() {
    Plotly.restyle(timeline, { visible: repos.map(function (repo) { return !state.hidden[repo.index]; }) });
  }

  // Dimming uses the traces' own opacity, which Plotly can change without recalculating anything
  function applyHighlight() {
    Plotly.restyle(timeline, {
      opacity: repos.map(function (repo) {
        return state.highlight === null || state.highlight === repo.index ? 1 : DIMMED_OPACITY;
      })
    });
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
    mark.setAttribute('fill-opacity', MARKER_OPACITY);
    mark.setAttribute('stroke', token('--chart-outline'));
    mark.setAttribute('stroke-opacity', MARKER_OPACITY);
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

    button.appendChild(swatch(repo));
    button.appendChild(text);
    button.appendChild(side);
    item.appendChild(button);
    return { repo: repo, item: item, button: button, count: count };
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
    var queued = false;
    new ResizeObserver(function () {
      if (queued) {
        return;
      }
      queued = true;
      window.requestAnimationFrame(function () {
        queued = false;
        Plotly.Plots.resize(chart);
      });
    }).observe(chart);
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
      if (range[0] !== state.range[0] || range[1] !== state.range[1]) {
        state.range = range;
        render();
      }
    });
  }

  // "dump" in the address makes the page describe what it drew, for automated checks
  function writeDump() {
    var summary = {
      traces: timeline.data.map(function (trace) {
        return {
          name: trace.name,
          x: trace.x,
          y: trace.y,
          size: trace.marker.size,
          symbol: trace.marker.symbol,
          colour: trace.marker.color,
          customdata: trace.customdata,
          visible: trace.visible === undefined ? true : trace.visible,
          opacity: trace.opacity === undefined ? 1 : trace.opacity
        };
      }),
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
    if (+options.height > 0) {
      // a fixed chart height, for screenshots that must not depend on the window
      root.style.setProperty('--timeline-height', +options.height + 'px');
    }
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
      }
    });
  }

  readInitialState();
  describePeriod();
  buildPresets();
  buildHeatmap();
  rows = repos.map(buildRow);
  wireRepoList();
  wireCommitList();
  Plotly.newPlot(timeline, buildTraces(), buildLayout(), { displaylogo: false }).then(function () {
    state.range = visibleRange();
    if (state.highlight !== null) {
      applyHighlight();
    }
    timeline.on('plotly_relayout', onRangeChange);
    render();
    followSize(timeline);
    followSize(daily);
    replayActions();
    root.setAttribute('data-ready', '1');
  });
})();
