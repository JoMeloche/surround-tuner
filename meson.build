project('surround-tuner', 'c', version: '0.2.1', meson_version: '>= 0.62.0',
        default_options: ['buildtype=release', 'warning_level=2'])

app_id = 'io.github.jomeloche.SurroundTuner'
python = import('python').find_installation('python3')
pkgdatadir = get_option('prefix') / get_option('datadir') / 'surround-tuner'
plugindir = get_option('prefix') / get_option('libdir') / 'surround-tuner'

# The Python package, including its CSS and icons.
install_subdir('surround_tuner', install_dir: pkgdatadir, exclude_directories: ['__pycache__'])

# Noise removal for the microphone. The app copies this plugin to the user's
# config folder for the PipeWire on the host, so RNNoise is linked in
# statically: the host doesn't need to have it. Without RNNoise the app still
# builds, and falls back to PipeWire's own (simpler) noise removal.
rnnoise = dependency('rnnoise', version: '>= 0.2', static: true, required: get_option('mic_plugin'))
if rnnoise.found()
  cc = meson.get_compiler('c')
  mic_plugin = shared_module('mic_cleanup', 'plugin/mic_cleanup.c',
    name_prefix: '',
    dependencies: [rnnoise, cc.find_library('m')],
    gnu_symbol_visibility: 'hidden',
    link_args: ['-Wl,--exclude-libs,ALL'],
    install: true,
    install_dir: plugindir,
  )
endif

conf = configuration_data()
conf.set('pkgdatadir', pkgdatadir)
conf.set('plugindir', plugindir)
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
