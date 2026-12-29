cmake_minimum_required(VERSION 3.20)
project(random_chess LANGUAGES CXX)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

set(SANITIZE "" CACHE STRING "Stop at mistakes, slowly: address,undefined for memory or thread for threads")
if(SANITIZE)
  add_compile_options(-fsanitize=${SANITIZE} -fno-sanitize-recover=all -fno-omit-frame-pointer)
  add_link_options(-fsanitize=${SANITIZE})
else()
  add_compile_options(-march=native)  # For the machine it is built on.
  set(CMAKE_INTERPROCEDURAL_OPTIMIZATION ON)
endif()

add_library(random_chess_rules STATIC board.cpp rules.cpp)
target_include_directories(random_chess_rules PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_options(random_chess_rules PRIVATE -Wall -Wextra -Wpedantic -Wshadow)

# The engine, and the programs that use it.
find_package(Threads REQUIRED)
add_library(random_chess_engine STATIC judgement.cpp question.cpp search.cpp)
target_link_libraries(random_chess_engine PUBLIC random_chess_rules Threads::Threads)
target_compile_options(random_chess_engine PRIVATE -Wall -Wextra -Wpedantic -Wshadow)
foreach(program analysis bot)
  add_executable(${program} ${program}.cpp)
  target_link_libraries(${program} PRIVATE random_chess_engine)
  target_compile_options(${program} PRIVATE -Wall -Wextra -Wpedantic -Wshadow)
endforeach()

# The Python module, through which the server uses the rules.
find_package(Python 3.11 REQUIRED COMPONENTS Interpreter Development.Module)
execute_process(COMMAND ${Python_EXECUTABLE} -m pybind11 --cmakedir
                OUTPUT_VARIABLE pybind11_DIR OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
if(NOT pybind11_DIR)
  message(FATAL_ERROR "${Python_EXECUTABLE} has no pybind11. `uv run start.py --build` installs it and builds everything.")
endif()
find_package(pybind11 CONFIG REQUIRED)
pybind11_add_module(rules python.cpp)
target_link_libraries(rules PRIVATE random_chess_rules)
