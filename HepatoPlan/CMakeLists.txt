set(MODULE_NAME HepatoPlan)

set(MODULE_PYTHON_SCRIPTS
  ${MODULE_NAME}.py
  HepatoPlanLib/__init__.py
  HepatoPlanLib/analysis.py
  HepatoPlanLib/cli.py
  HepatoPlanLib/geometry.py
  HepatoPlanLib/labels.py
  HepatoPlanLib/optimize.py
  HepatoPlanLib/phantom.py
  HepatoPlanLib/report.py
  HepatoPlanLib/segmentation.py
  )

set(MODULE_PYTHON_RESOURCES
  Resources/Icons/${MODULE_NAME}.png
  )

slicerMacroBuildScriptedModule(
  NAME ${MODULE_NAME}
  SCRIPTS ${MODULE_PYTHON_SCRIPTS}
  RESOURCES ${MODULE_PYTHON_RESOURCES}
  WITH_GENERIC_TESTS
  )
