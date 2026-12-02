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
  var SYMBOLS = ['circle', 'square', 'diamond', 'cross', 'x', 'triangle-up'];
  // 8 hues in 3 tones. A repository keeps its slot between runs, so slot order must never change.
  var PALETTE = {
    light: [
      '#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948',
      '#03478f', '#a73b04', '#00764f', '#a97204', '#aa4c71', '#014b01', '#381b95', '#a10f1c',
      '#7eace8', '#feb397', '#92d9b6', '#fece8c', '#fec3d6', '#71ad6c', '#918fe3', '#fb9992'
    ]
  };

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
      commits: []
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

  // Marker diameter in pixels: grows with the order of magnitude of the changed lines
  function markerSize(lines) {
    return 7 + 3.5 * Math.min(Math.log10(1 + lines), 4);
  }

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

  // The view opens on the most recent 8 days; the range slider reaches the rest
  function initialRange() {
    var last = commits.reduce(function (latest, commit) {
      return commit.when > latest ? commit.when : latest;
    }, commits[0].when);
    var end = toMs(last) + DAY;
    return [fromMs(end - 8 * DAY), fromMs(end)];
  }

  function buildTraces() {
    return repos.map(function (repo) {
      var title = escapeForPlotly(collapse(repoTitle(repo)));
      return {
        type: 'scatter',
        mode: 'markers',
        name: escapeForPlotly(repoTitle(repo) + ' (' + repo.branches.join(', ') + ')'),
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
          symbol: SYMBOLS[repo.folderIndex % SYMBOLS.length],
          // The sizes are pixel diameters, independent of the other commits
          size: repo.commits.map(function (commit) { return markerSize(commit.lines); }),
          sizemode: 'diameter',
          sizeref: 1,
          opacity: 0.68,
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
      legend: {
        title: { text: 'Repository' },
        orientation: 'v',
        itemsizing: 'constant',
        tracegroupgap: 0,
        font: { size: 12 }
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

  // ---------------------------------------------------------------------------------------------
  // Header
  // ---------------------------------------------------------------------------------------------
  function describePeriod() {
    var text = 'last ' + meta.days + (meta.days === 1 ? ' day' : ' days');
    if (meta.demo) {
      text += ' · sample data';
    }
    document.getElementById('subtitle').textContent = text;
  }

  // ---------------------------------------------------------------------------------------------
  // Options in the address (#name=value&...). "dump" makes the page describe what it drew.
  // ---------------------------------------------------------------------------------------------
  function readOptions() {
    var options = {};
    location.hash.replace(/^#/, '').split('&').filter(Boolean).forEach(function (part) {
      var pieces = part.split('=');
      options[decodeURIComponent(pieces[0])] = decodeURIComponent(pieces.slice(1).join('=') || '');
    });
    return options;
  }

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
          visible: trace.visible === undefined ? true : trace.visible
        };
      }),
      range: timeline.layout.xaxis.range,
      categories: timeline.layout.yaxis.categoryarray.length,
      tickvals: timeline.layout.yaxis.tickvals
    };
    var holder = document.getElementById('dump') || document.createElement('script');
    holder.id = 'dump';
    holder.type = 'application/json';
    holder.textContent = JSON.stringify(summary).replace(/</g, '\\u003c');
    document.body.appendChild(holder);
  }

  var options = readOptions();
  describePeriod();
  Plotly.newPlot(timeline, buildTraces(), buildLayout(), { responsive: true, displaylogo: false }).then(function () {
    if ('dump' in options) {
      writeDump();
    }
    root.setAttribute('data-ready', '1');
  });
})();
