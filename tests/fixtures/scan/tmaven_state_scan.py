"""tMAVEN state scan: fit one tMAVEN model at several numbers of states and save
one histogram per fit plus a table of ELBO (or log-likelihood) vs number of states.

HOW TO RUN (inside tMAVEN 0.3.0, nothing to install)
  1. Open your dataset in tMAVEN as usual (set pre/post times, select the molecules you want on).
  2. Edit the USER SETTINGS block just below (model name and list of state numbers).
  3. Menu  Scripts > Run Script  and pick this file  (or add it to the Scripts toolbar with "+").
  The GUI is busy while the fits run (same as a normal model run); progress goes to the tMAVEN log
  and to the console. Every fit is also left in  Modeling > Change Active, like a normal GUI run.

WHAT IT DOES
  For each number of states K it sets tMAVEN's own nstates preference for the chosen model and calls the
  exact function the Modeling > Models menu calls (maven.modeler.run_*), on the molecules that are on,
  with your current tMAVEN preferences (priors, restarts, iterations, convergence, data type, clipping).
  So every number in the table is what the GUI itself stores in the model (model.likelihood).

OUTPUT  (folder  tmaven_scan_<model>_<YYYY-MM-DD_HHMMSS>  next to the dataset; see OUTPUT_DIR)
  hist_<model>_K<k>.png     data histogram (molecules on, pre/post window) with that fit's states:
                            one Gaussian per state, N(mean, SD) weighted by the state population,
                            the sum of the states, and dashed lines at the state means
  scan_<model>.csv          one row per K: score (ELBO or log-likelihood, column says which),
                            difference from the best K, means, SDs, populations, iterations, runtime
  scan_<model>_score.png    score vs number of states
  scan_<model>_log.txt      settings and tMAVEN preferences used

Written 2026-10-16 for tMAVEN 0.3.0 (pip metadata says 0.2.4). Uses only tMAVEN, numpy and matplotlib.
"""

# ============================== USER SETTINGS ==============================
MODEL = 'vbConsensus'          # one of the names in MODELS below (as in the Modeling > Models menu)
NSTATES = [1, 2, 3, 4, 5]      # numbers of states to fit, in order

OUTPUT_DIR = None              # None = next to the dataset (tMAVEN's last-opened folder); or a folder path
KEEP_MODELS = True             # True = leave every fit in Modeling > Change Active; False = remove them afterwards
ACTIVATE_BEST = True           # True = make the best-scoring fit the active model at the end

# Optional overrides of tMAVEN preferences for this run only (None = use what is set in tMAVEN).
NRESTARTS = None               # modeler.nrestarts   (tMAVEN default 5)
MAXITERS = None                # modeler.maxiters    (tMAVEN default 100)
CONVERGE = None                # modeler.converge    (tMAVEN default 1e-8)

HIST_RANGE = (-0.2, 1.2)       # x range of the histograms
HIST_BINS = 141
# ==========================================================================

import os
import time
import logging
import numpy as np

# name -> (modeler method the GUI menu calls, nstates preference it reads, menu path)
MODELS = {
	'K-means':                  ('run_kmeans',             'modeler.kmeans.nstates',   'Mixtures > K-means'),
	'vbGMM':                    ('run_vbgmm',              'modeler.vbgmm.nstates',    'Mixtures > vbGMM'),
	'mlGMM':                    ('run_mlgmm',              'modeler.mlgmm.nstates',    'Mixtures > mlGMM'),
	'vbHMM -> K-means':         ('run_kmeans_vbhmm',       'modeler.vbhmm.nstates',    'Composite HMMs > vbHMM -> K-means'),
	'mlHMM -> K-means':         ('run_kmeans_mlhmm',       'modeler.mlhmm.nstates',    'Composite HMMs > mlHMM -> K-means'),
	'vbHMM -> vbGMM':           ('run_vbgmm_vbhmm',        'modeler.vbhmm.nstates',    'Composite HMMs > vbHMM -> vbGMM'),
	'vbHMM -> Threshold':       ('run_threshold_vbhmm',    'modeler.vbhmm.nstates',    'Composite HMMs > vbHMM -> Threshold'),
	'vbConsensus':              ('run_vbconhmm',           'modeler.vbconhmm.nstates', 'Global HMMs > vbConsensus'),
	'vbConsensus -> Threshold': ('run_threshold_vbconhmm', 'modeler.vbconhmm.nstates', 'Global HMMs > vbConsensus -> Threshold'),
	'ebHMM':                    ('run_ebhmm',              'modeler.ebhmm.nstates',    'Global HMMs > ebHMM'),
}

# model.type values whose own variances are fitted to the data (others are fitted to Viterbi paths,
# so their state SDs are taken from the data points each state is assigned to)
DIRECT_FIT_TYPES = ['vb GMM', 'ml GMM', 'vb Consensus HMM', 'eb HMM', 'kmeans', 'threshold']

_log = logging.getLogger('tmaven.state_scan')


def say(msg):
	_log.info(msg)
	print('[state scan] ' + msg, flush=True)


def _last(lik):
	"""Final value of a tMAVEN likelihood record (2D: [iteration, component] with ELBO in column 0; 1D; scalar)."""
	if lik is None:
		return np.nan
	a = np.asarray(lik, dtype=float)
	if a.ndim == 0:
		return float(a)
	if a.ndim == 1:
		return float(a[-1]) if a.size else np.nan
	return float(a[-1, 0]) if a.shape[0] else np.nan


def _trace_sum(result):
	"""Sum of the per-molecule fit scores kept in result.trace_level (composite models)."""
	tl = getattr(result, 'trace_level', None)
	if not tl:
		return np.nan
	return float(np.nansum([_last(getattr(t, 'likelihood', None)) for t in tl.values()]))


def score_of(result):
	"""(score, score_type, extra_score, extra_type) for a tMAVEN model, read from what tMAVEN stores.

	The primary score is the number tMAVEN's own '+ Model selection' runs rank by, where one exists."""
	t = result.type
	if t in ['vb GMM', 'vb Consensus HMM']:
		return _last(result.likelihood), 'ELBO', np.nan, ''
	if t == 'eb HMM':
		return _last(result.likelihood), 'ELBO (ebHMM evidence lower bound, summed over molecules)', np.nan, ''
	if t == 'ml GMM':
		return _last(result.likelihood), 'log-likelihood (ML, includes tMAVEN outlier class)', np.nan, ''
	if t == 'vb GMM + vb HMM':
		return (_last(result.likelihood), 'ELBO of vbGMM stage on Viterbi paths (what tMAVEN model selection ranks by)',
				_trace_sum(result), 'sum of per-molecule vbHMM ELBOs')
	if t in ['kmeans + vb HMM', 'threshold + vb HMM']:
		return _trace_sum(result), 'sum of per-molecule vbHMM ELBOs (each molecule: best of 1..K states)', np.nan, ''
	if t == 'kmeans + ml HMM':
		return _trace_sum(result), 'log-likelihood (sum of per-molecule mlHMM fits)', np.nan, ''
	if t == 'threshold + vbConsensus':
		return _last(result.consensusmodel.likelihood), 'ELBO of vbConsensus stage', np.nan, ''
	if t == 'kmeans':
		return np.nan, 'none (K-means has no likelihood)', np.nan, ''
	return _last(getattr(result, 'likelihood', None)), 'likelihood as stored by tMAVEN', np.nan, ''


def windows(maven, ran):
	pre, post = maven.data.pre_list, maven.data.post_list
	return [(int(i), int(pre[i]), int(post[i])) for i in ran]


def state_table(maven, result, dtype):
	"""Means, SDs and populations of the fitted states (sorted by mean), plus the data the model saw."""
	n = int(result.nstates)
	mean = np.asarray(result.mean, float)[:n]  # mlGMM carries an extra outlier class at the end
	var = np.asarray(result.var, float)[:n]
	frac = np.asarray(result.frac, float)[:n]
	frac = frac / frac.sum() if frac.sum() > 0 else frac

	ok, data = maven.modeler.get_data(dtype)
	ran = [int(np.ravel(r)[0]) if np.ndim(r) else int(r) for r in np.atleast_1d(result.ran)]
	win = windows(maven, ran)
	x = np.concatenate([data[i, a:b] for i, a, b in win]) if win else np.array([])

	sd = np.sqrt(np.clip(var, 0, None))
	sd_source = 'model'
	tl = getattr(result, 'trace_level', None)
	if result.type not in DIRECT_FIT_TYPES and tl:
		# composite models: stage 2 was fitted to Viterbi paths, so its variances describe the paths, not the data.
		# Give each frame to the state whose mean is nearest its molecule's Viterbi value and take a robust SD
		# (1.4826 x MAD) of the data in each state, inside tMAVEN's clip range.
		vit = []
		for i, a, b in win:
			t = tl.get(str(i))
			v = np.asarray(t.idealized, float)[a:b] if t is not None and getattr(t, 'idealized', None) is not None else np.full(b - a, np.nan)
			vit.append(v)
		vit = np.concatenate(vit) if vit else np.array([])
		lo, hi = maven.prefs['modeler.clip_min'], maven.prefs['modeler.clip_max']
		good = np.isfinite(x) & np.isfinite(vit) & (x >= lo) & (x <= hi)
		c = np.full(x.size, -1)
		c[good] = np.abs(vit[good, None] - mean[None, :]).argmin(1)
		sd = np.array([1.4826 * np.median(np.abs(x[c == k] - np.median(x[c == k]))) if np.sum(c == k) > 1 else np.nan for k in range(n)])
		sd_source = 'data of each state (robust SD)'

	o = np.argsort(mean)
	return mean[o], sd[o], frac[o], x[np.isfinite(x)], sd_source


def plot_hist(fname, x, mean, sd, frac, title, subtitle):
	from matplotlib.figure import Figure
	from matplotlib.backends.backend_agg import FigureCanvasAgg
	fig = Figure(figsize=(5.0, 3.6), dpi=200)
	FigureCanvasAgg(fig)
	ax = fig.add_subplot(111)
	lo, hi = HIST_RANGE
	ax.hist(x, bins=HIST_BINS, range=(lo, hi), density=True, color='0.75', edgecolor='0.55', lw=0.3)
	xx = np.linspace(lo, hi, 1000)
	total = np.zeros_like(xx)
	colors = ['#1f77b4', '#d62728', '#2ca02c', '#9467bd', '#ff7f0e', '#8c564b', '#e377c2', '#17becf']
	# density of the plotted range only, so curves sit on the histogram even if data fall outside it
	inside = np.mean((x >= lo) & (x <= hi)) if x.size else 1.
	for k in range(mean.size):
		if not (np.isfinite(sd[k]) and sd[k] > 0):
			continue
		yk = frac[k] * np.exp(-0.5 * ((xx - mean[k]) / sd[k]) ** 2) / (np.sqrt(2 * np.pi) * sd[k]) / max(inside, 1e-12)
		total += yk
		c = colors[k % len(colors)]
		ax.plot(xx, yk, color=c, lw=1.2, label='%.2f  (%.0f%%)' % (mean[k], 100 * frac[k]))
		ax.axvline(mean[k], color=c, ls='--', lw=0.8)
	if mean.size > 1:
		ax.plot(xx, total, color='k', lw=1.0, label='sum')
	ax.set_xlim(lo, hi)
	ax.set_xlabel('FRET efficiency')
	ax.set_ylabel('Probability density')
	ax.set_title(title, fontsize=9, pad=24)
	ax.text(0.5, 1.02, subtitle, transform=ax.transAxes, ha='center', va='bottom', fontsize=6.5, color='0.25')
	ax.legend(fontsize=6.5, frameon=False, title='mean (population)', title_fontsize=6.5, loc='upper right')
	fig.tight_layout()
	fig.savefig(fname)


def plot_scores(fname, rows, model):
	from matplotlib.figure import Figure
	from matplotlib.backends.backend_agg import FigureCanvasAgg
	ks = [r['nstates'] for r in rows if np.isfinite(r['score'])]
	sc = [r['score'] for r in rows if np.isfinite(r['score'])]
	if not ks:
		return
	fig = Figure(figsize=(4.0, 3.0), dpi=200)
	FigureCanvasAgg(fig)
	ax = fig.add_subplot(111)
	ax.plot(ks, sc, 'o-', color='k')
	b = int(np.argmax(sc))
	ax.plot(ks[b], sc[b], 'o', color='#d62728', ms=9, mfc='none')
	ax.set_xticks(ks)
	ax.set_xlabel('Number of states')
	ax.set_ylabel(rows[0]['score_type'].split(' (')[0])
	ax.set_title(model, fontsize=9)
	fig.tight_layout()
	fig.savefig(fname)


def write_csv(fname, rows):
	import csv
	keys = []
	for r in rows:
		keys += [k for k in r if k not in keys]
	with open(fname, 'w', newline='', encoding='utf-8') as fh:
		w = csv.DictWriter(fh, fieldnames=keys)
		w.writeheader()
		for r in rows:
			w.writerow({k: ('' if isinstance(v, float) and not np.isfinite(v) else v) for k, v in r.items()})


def safe_name():
	return MODEL.replace(' -> ', '-').replace(' ', '').replace('>', '')


def output_folder(maven, gui):
	if OUTPUT_DIR:
		base = OUTPUT_DIR
	elif gui is not None and getattr(gui, 'lwd', None) and os.path.isdir(gui.lwd):
		base = gui.lwd  # folder of the last file opened in tMAVEN
	else:
		base = os.getcwd()
		for s in getattr(maven.smd, 'source_names', []):
			p = str(s).split(':', 2)
			p = ':'.join(p[:2]) if len(p) > 2 else str(s)
			if os.path.isfile(p):
				base = os.path.dirname(p)
				break
	out = os.path.join(base, 'tmaven_scan_%s_%s' % (safe_name(), time.strftime('%Y-%m-%d_%H%M%S')))
	os.makedirs(out, exist_ok=True)
	return out


def set_pref(maven, key, value):
	maven.prefs[key] = value
	if maven.prefs[key] != value:
		raise ValueError('tMAVEN refused %s = %r (expected type %s)' % (key, value, maven.prefs.dtype(key).__name__))


def main(maven, gui=None):
	if MODEL not in MODELS:
		raise ValueError('MODEL must be one of: ' + ', '.join(MODELS))
	if maven.data.nmol == 0:
		raise ValueError('No dataset is open in tMAVEN')
	method, nkey, menu = MODELS[MODEL]
	run = getattr(maven.modeler, method)
	dtype = maven.prefs['modeler.dtype']

	saved = {k: maven.prefs[k] for k in [nkey, 'modeler.nrestarts', 'modeler.maxiters', 'modeler.converge']}
	out = output_folder(maven, gui)
	safe = safe_name()
	n_on = int(maven.modeler.get_trace_keep().sum())
	say('%s (%s), K = %s, %d molecules on, output %s' % (MODEL, menu, NSTATES, n_on, out))

	rows, fits = [], []
	try:
		if NRESTARTS is not None: set_pref(maven, 'modeler.nrestarts', int(NRESTARTS))
		if MAXITERS is not None: set_pref(maven, 'modeler.maxiters', int(MAXITERS))
		if CONVERGE is not None: set_pref(maven, 'modeler.converge', float(CONVERGE))
		for k in NSTATES:
			set_pref(maven, nkey, int(k))
			n0 = len(maven.modeler.models)
			t0 = time.time()
			say('fitting K = %d ...' % k)
			try:
				run()
			except Exception as e:
				say('K = %d failed: %s' % (k, e))
			dt = time.time() - t0
			if len(maven.modeler.models) == n0:
				rows.append(dict(model=MODEL, nstates=int(k), score=np.nan, score_type='fit failed (see tMAVEN log)'))
				continue
			res = maven.modeler.models[-1]
			score, stype, extra, etype = score_of(res)
			mean, sd, frac, x, sd_src = state_table(maven, res, dtype)
			row = dict(model=MODEL, tmaven_type=res.type, nstates=int(k), nstates_fit=int(res.nstates),
					   score=score, score_type=stype, delta_from_best=np.nan, best=False,
					   means=' '.join('%.4f' % v for v in mean), sds=' '.join('%.4f' % v for v in sd),
					   populations=' '.join('%.4f' % v for v in frac), sd_source=sd_src,
					   n_molecules=len(np.atleast_1d(res.ran)), n_frames=int(x.size),
					   iterations=int(np.ravel(getattr(res, 'iteration', -1))[0]) if getattr(res, 'iteration', None) is not None else '',
					   seconds=round(dt, 1), model_id=hex(id(res)))
			if etype:
				row['extra_score'] = extra
				row['extra_score_type'] = etype
			rows.append(row)
			fits.append((row, res))
			say('K = %d done in %.1f s: %s = %s; means %s' % (k, dt, stype.split(' (')[0], '%.3f' % score if np.isfinite(score) else 'n/a', row['means']))
			plot_hist(os.path.join(out, 'hist_%s_K%d.png' % (safe, k)), x, mean, sd, frac,
					  '%s, K = %d' % (MODEL, k),
					  '%s = %s\n%d molecules, %d frames; state SD from %s' % (stype.split(' (')[0], '%.1f' % score if np.isfinite(score) else 'n/a', row['n_molecules'], x.size, sd_src))
	finally:
		for key, v in saved.items():
			maven.prefs.__setitem__(key, v, quiet=True)

	sc = np.array([r['score'] for r in rows], float)
	if np.isfinite(sc).any():
		b = int(np.nanargmax(sc))
		for i, r in enumerate(rows):
			r['delta_from_best'] = r['score'] - sc[b] if np.isfinite(r['score']) else np.nan
			r['best'] = (i == b)
		say('best K = %d (%s = %.3f)' % (rows[b]['nstates'], rows[b]['score_type'].split(' (')[0], sc[b]))
	write_csv(os.path.join(out, 'scan_%s.csv' % safe), rows)
	plot_scores(os.path.join(out, 'scan_%s_score.png' % safe), rows, MODEL)
	with open(os.path.join(out, 'scan_%s_log.txt' % safe), 'w', encoding='utf-8') as fh:
		fh.write('tMAVEN state scan %s\nmodel %s (%s, maven.modeler.%s)\nK %s\nmolecules on %d of %d\n\n'
				 % (time.ctime(), MODEL, menu, method, NSTATES, n_on, maven.data.nmol))
		fh.write('overrides: nrestarts %s, maxiters %s, converge %s\n\ntMAVEN preferences used:\n' % (NRESTARTS, MAXITERS, CONVERGE))
		for key in sorted(maven.prefs.keys()):
			if key.startswith('modeler.') and not key.startswith('modeler.biasd'):
				fh.write('%s: %s\n' % (key, maven.prefs[key]))

	if not KEEP_MODELS:
		maven.modeler.remove_models([i for i, m in enumerate(maven.modeler.models) if any(m is f for _, f in fits)])
	elif ACTIVATE_BEST:
		for row, res in fits:
			if row['best']:
				maven.modeler.set_model(maven.modeler.models.index(res))
	say('finished; results in ' + out)
	return out, rows


if 'maven' in globals():  # run by tMAVEN's script runner (Scripts > Run Script), which provides `maven` and `gui`
	main(maven, globals().get('gui'))
