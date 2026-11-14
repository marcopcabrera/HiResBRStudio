pkgdatadir = get_option('prefix') / get_option('datadir') / meson.project_name()
moduledir = pkgdatadir / 'hires_br_studio'
gnome = import('gnome')

gnome.compile_resources('hires-br-studio',
  'hires-br-studio.gresource.xml',
  gresource_bundle: true,
  install: true,
  install_dir: pkgdatadir,
)

python = import('python')

conf = configuration_data()
conf.set('PYTHON', python.find_installation('python3').full_path())
conf.set('VERSION', meson.project_version())
conf.set('localedir', get_option('prefix') / get_option('localedir'))
conf.set('pkgdatadir', pkgdatadir)

configure_file(
  input: 'hires-br-studio.in',
  output: 'hires-br-studio',
  configuration: conf,
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x'
)

hires_br_studio_sources = [
  '__init__.py',
  'main.py',
  'window.py',
]

install_data(hires_br_studio_sources, install_dir: moduledir)
install_subdir('core', install_dir: moduledir)
