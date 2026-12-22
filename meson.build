project('surround-tuner', 'c', version: '0.2.1', meson_version: '>= 0.62.0',
  default_options: ['buildtype=release', 'c_std=gnu11'])

app_id = 'io.github.jomeloche.SurroundTuner'
python = import('python').find_installation('python3')
pkgdatadir = get_option('prefix') / get_option('datadir') / 'surround-tuner'

# The Python package, including its CSS and icons.
install_subdir('surround_tuner', install_dir: pkgdatadir, exclude_directories: ['__pycache__'])

# Shown by the app as "What's new".
install_data('CHANGELOG.md', install_dir: pkgdatadir)

# Night mode, dialogue boost, volume leveling and footstep boost. A LADSPA
# plugin that the app copies to where the host's PipeWire can load it.
shared_module('surround_tuner_dsp', 'plugin/surround_tuner_dsp.c',
  name_prefix: '',
  gnu_symbol_visibility: 'hidden',
  install: true,
  install_dir: pkgdatadir / 'surround_tuner' / 'lib',
)

conf = configuration_data()
conf.set('pkgdatadir', pkgdatadir)
configure_file(
  input: 'bin/surround-tuner.in',
  output: 'surround-tuner',
  configuration: conf,
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x',
)

install_data('data' / app_id + '.desktop', install_dir: get_option('datadir') / 'applications')
install_data('data' / app_id + '.metainfo.xml', install_dir: get_option('datadir') / 'metainfo')
install_subdir('data/icons/hicolor', install_dir: get_option('datadir') / 'icons')
