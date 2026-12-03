# CMake toolchain for hdf5-metno-src (the CGNS writer's HDF5, D2), set by .cargo/config.toml.
# HDF5 compiles its configuration into the library (`H5build_settings`, `H5_DEFAULT_PLUGINDIR`)
# and `__FILE__` into its error stack; without this file the extension's bytes would carry the
# configure date, the cargo build directory and the registry path, and opencad's mesh keys
# (which hash the extension) would depend on where and when it was built.

# "Configured on": a fixed date (string(TIMESTAMP) honours SOURCE_DATE_EPOCH, in local time).
set(ENV{SOURCE_DATE_EPOCH} 0)
set(ENV{TZ} UTC)

# "Installation point" and the plugin path: install where cmake-rs asks (OUT_DIR) through the
# staging prefix, and configure against a fixed prefix.
set(_opengrid_prefix "/usr/local/hdf5")
if(DEFINED CMAKE_INSTALL_PREFIX AND NOT CMAKE_INSTALL_PREFIX STREQUAL _opengrid_prefix)
  set(CMAKE_STAGING_PREFIX "${CMAKE_INSTALL_PREFIX}" CACHE PATH "" FORCE)
  set(CMAKE_INSTALL_PREFIX "${_opengrid_prefix}" CACHE PATH "" FORCE)
endif()
set(H5_DEFAULT_PLUGINDIR "${_opengrid_prefix}/lib/plugin" CACHE STRING "")

# "Module Directory": HDF5 builds no Fortran here; keep the build directory out of the record.
set(CMAKE_Fortran_MODULE_DIRECTORY "/usr/local/hdf5/mod" CACHE PATH "")

# `__FILE__` in HDF5's error stack: relative to its source root, not the cargo registry.
add_compile_options("-ffile-prefix-map=${CMAKE_SOURCE_DIR}=hdf5")
