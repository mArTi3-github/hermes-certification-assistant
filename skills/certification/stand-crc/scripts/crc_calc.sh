#!/bin/bash

#set -x # [DEBUG] Выводить на экран выполняющиеся строки кода

# Резервируем текущую локаль
LANG_BACKUP=$LANG
# Устанавливаем локаль en_US.UTF-8 (для корректной работы сигнатур исполняемых файлов)
LANG=en_US.UTF-8

# Задаем значения по умолчанию для переменных
PRODUCT_DIRECTORIES_LIST="product_directories.list"
REFERENCE_DIR="./reference"
PRODUCT_NAME="product"
PRODUCT_VERSION="1.0"
OUTPUT_DIR="./crc_calc_results"
UFIX_PATH="./ufix"
USE_UFIX=false
USE_SHA256SUM=true
USE_GOSTSUM=true
GENERATE_REFERENCES=false

export tmpdir=$(mktemp -d)

# Функция отображения инструкции
display_usage() { 
  cat << EOF
Usage: sudo $(basename $0) [OPTIONS]

Options:
  -a, --algorithms algo1[,algo2,...]  Set crc algorithms (possible values: ufix, sha256sum, gostsum).
                                      Default value is 'sha256sum,gostsum'
  -h, --help                          Display this help message
  -o, --output-dir PATH               Path to directory where to save the results. 
                                      Default value is '$OUTPUT_DIR'
  -p, --product-name NAME             Name of the product
                                      Default value is '$PRODUCT_NAME'
  --product-version VERSION           Version of the product
                                      Default value is '$PRODUCT_VERSION'
  -r, --reference-dir PATH            Path to directory with reference data for CRC calculation. 
                                      Default value is '$REFERENCE_DIR'
  -u, --ufix-path PATH                Path to "ufix" executable. 
                                      Default path to ufix is '$UFIX_PATH'
  --generate-references               Calc reference files (filelists and CRC files) to the directory with reference data
  --crc-calc-type executables|all     Set CRC calculation mode (only executable files or for all files)

Prerequisites: 
  - 'file' utility (if '--generate-references' option is used). To install, run: 'sudo apt install binutils'
  - 'gostsum' utility (if using the 'gostsum' algorithm). To install, run: 'sudo apt install gostsum'
  - 'sha256sum' utility (if using the 'sha256sum' algorithm). To install, run: 'sudo apt install coreutils'
  - 'ufix' utility (a commercial tool used for calculating checksums for software certified by FSTEC of Russia)
  - 'xargs' utility (if '--generate-references' option is used). To install, run: 'sudo apt install xargs'

Notes: 
  - File '$PRODUCT_DIRECTORIES_LIST' in the directory with reference data must always been present. 
    The file must be generated manually during the certification process 
  - 'nohup' functionality in Astra linux is disabled by default. To enable, set 'KillUserProcesses=no' 
    in '/etc/systemd/logind.conf'

Examples:
  Run with all crc algorithms:
    sudo $(basename $0) -u /path/to/ufix -o /path/to/results/dir -a ufix,sha256sum,gostsum -p ptisim --product-version 4.5 -r /path/to/reference/dir --crc-calc-type executables
  Run without stopping script if SSH connection is lost 
  (to see progress: 'tail -f ./nohup.out', to stop background process: 
  'ps aux | grep '$(basename $0)' -> 'sudo kill <assosiated PIDs>'):
    nohup sudo $(basename $0) -a ufix -o /path/to/results/dir -u /path/to/ufix -p ptisim --product-version 4.5 -r /path/to/reference/dir --crc-calc-type executables &                                        
  Run with mode to create reference file lists and CRC data:
    sudo $(basename $0) -u /path/to/ufix -o /path/to/results/dir -a ufix,sha256sum,gostsum -p ptisim --product-version 4.5 -r /path/to/reference/dir --generate-references --crc-calc-type executables

EOF
}

# Парсим аргументы
while [[ $# -gt 0 ]]; do
  case $1 in
    -a|--algorithms)
      USE_UFIX=false
      USE_SHA256SUM=false
      USE_GOSTSUM=false
      IFS=',' read -ra ALGORITHMS <<< "$2"
      for algo in "${ALGORITHMS[@]}"; do
        case $algo in
          ufix)
            USE_UFIX=true
            ;;
          sha256sum)
            USE_SHA256SUM=true
            ;;
          gostsum)
            USE_GOSTSUM=true
            ;;
          *)
            echo "Unknown algorithm: $algo"
            display_usage
            exit 1
            ;;
        esac
      done
      shift 2
      ;;
    -h|--help)
      display_usage
      exit 0
      ;;
    -o|--output-dir)
      OUTPUT_DIR="$2/crc_calc_results"
      shift 2 # past argument and value
      ;;
    -p|--product-name)
      PRODUCT_NAME="$2"
      shift 2 # past argument and value
      ;;
    --product-version)
      PRODUCT_VERSION="$2"
      shift 2 # past argument and value
      ;;
    -r|--reference-dir)
      REFERENCE_DIR="$2"
      shift 2 # past argument and value
      ;;
    -u|--ufix-path)
      UFIX_PATH="$2"
      shift 2 # past argument and value
      ;;
    --generate-references)
      GENERATE_REFERENCES=true
      shift # past argument
      ;;
    --crc-calc-type)
      CRC_CALC_TYPE="$2"
      shift 2 # past argument and value
      ;;
    -*|--*|*)
      echo "Unknown option '$1'"
      display_usage
      exit 1
      ;;
  esac
done

# Блок проверки ошибок
# Проверяем, что задан хотя бы 1 алгоритм снятия КС
if [ $USE_UFIX == false ] && [ $USE_SHA256SUM == false ] && [ $USE_GOSTSUM == false ]; then
    echo "Error: At least 1 CRC algorithm must be set"
    display_usage
    exit
fi

# Проверяем, что передан корректный путь к ufix (если задано использование ufix)
if [[ $USE_UFIX == true ]]; then
  if [ -z $UFIX_PATH ] || [ ! -f $UFIX_PATH ]; then
    echo "Error: The path to the ufix executable has not been set or the path is incorrect"
    display_usage
    exit
  fi
fi

# Проверяем, что в системе установлен sha256sum (если задано использование sha256sum)
if [[ $USE_SHA256SUM == true ]]; then
  if ! command -v sha256sum &> /dev/null; then
    echo "Error: sha256sum not found. Try \`sudo apt install coreutils\`"
    display_usage
    exit
  fi
fi

# Проверяем, что в системе установлен gostsum (если задано использование gostsum)
if [[ $USE_GOSTSUM == true ]]; then
  if ! command -v gostsum &> /dev/null; then
    echo "Error: gostsum not found. Try \`sudo apt install gostsum\`"
    display_usage
    exit
  fi
fi

# Если установлен режим расчета эталонных КС, проверяем, что в системе установлен file
if [[ $GENERATE_REFERENCES == true ]]; then
  if ! command -v file &> /dev/null; then
      echo "Error: utility 'file' is not installed. Try \`sudo apt install binutils\`"
      exit 1
  fi
fi

# Если установлен режим расчета эталонных КС, проверяем, что в системе установлен xargs
if [[ $GENERATE_REFERENCES == true ]]; then
  if ! command -v xargs &> /dev/null; then
    echo "Error: utility 'xargs' is not installed. Try \`sudo apt install findutils\`"
    exit 1
  fi
fi

# Проверяем, что скрипт запущен от имени root (для гарантированного доступа к файлам продукта) - неактуально, т.к. снимаем не в контейнерах
#if [[ $EUID -ne 0 ]]; then
#   echo "This script must be run as root (to access files inside the containers from the host)"
#   exit 1
#fi

# Проверяем, что передан корректный путь к папке REFERENCE_DIR
if [ ! -d $REFERENCE_DIR ]; then
  echo "Error: The path to the reference dir has not been set or the path is incorrect"
  display_usage
  exit
fi

# Проверяем, что существует файл со списком директорий продукта (всегда должен присутствовать)
if [ ! -f $REFERENCE_DIR/$PRODUCT_DIRECTORIES_LIST ]; then
  echo "Error: File with product directories ('$REFERENCE_DIR/$PRODUCT_DIRECTORIES_LIST') not found. "
  display_usage
  exit
fi

# Проверяем, что передан корректный режим снятия КС
if [ "$CRC_CALC_TYPE" != "all" ] && [ "$CRC_CALC_TYPE" != "executables" ]; then
  echo "Error: Unknown option for --crc-calc-type ("$CRC_CALC_TYPE")"
  display_usage
  exit
fi

# Удаляем данные с прошлых запусков скрипта
echo "Removing old results and temp directory"
rm -rf $tmpdir $OUTPUT_DIR
# Создаем директорию для результатов (если она еще не создана)
mkdir -p $tmpdir $OUTPUT_DIR
chmod a+rw $tmpdir $OUTPUT_DIR

# Задаем путь к файлу со списком исполянемых файлов продукта
REFERENCE_FILE_LIST_PATH="${REFERENCE_DIR}/${PRODUCT_NAME}_${PRODUCT_VERSION}.files"

# Выбираем режим работы: генерация эталонных списков файлов и КС или сравнение с эталонными значениями
# Если выбран режим генерации эталонных списков файлов и КС, то проходим по списку директорий продукта и ищем в них исполняемые файлы, в итоге создаем файл с общим списком исполняемых файлов продукта
if [[ $GENERATE_REFERENCES == true ]]; then
  # Удаляем файл со списком исполняемых файлов, если он есть
  rm -rf $REFERENCE_FILE_LIST_PATH

  for PRODUCT_DIRECTORY in $(cat ${REFERENCE_DIR}/${PRODUCT_DIRECTORIES_LIST}); do
    if [ ! -d $REFERENCE_DIR ]; then
      echo "Error: The path to the product dir \"$PRODUCT_DIRECTORY\" not found"
      continue
    fi
    # Если задан режим расчета только для исполняемых файлов
    if [ "$CRC_CALC_TYPE" == "executables" ]; then
      # Ищем исполняемые файлы в папке из списка (параллельная версия, без информации о прогрессе)
      echo "[GENERATE_REFERENCES == true] Creating executables list for directory ${PRODUCT_DIRECTORY} ..."
      find "$PRODUCT_DIRECTORY" 2>/dev/null -type f -print0 | xargs -0 -P $(nproc) -I {} sh -c '
        file="$1"
        executable_extension=$(echo $file | grep -E -i -h -o "\.(js|py|dll|sh|php|exe)$")
        if [ ! -z "$executable_extension" ]; then
          echo "$file" >> "${tmpdir}/file_list"
        else 
          executable_signature=$(file $file | grep -o "executable")
          if [ ! -z "$executable_signature" ]; then
            echo "$file" >> "${tmpdir}/file_list"
          fi
        fi' sh {}
      echo "Total files added to the list of executable files: $(wc -l < "${tmpdir}/file_list")"
    elif [ "$CRC_CALC_TYPE" == "all" ]; then
      echo "[GENERATE_REFERENCES == true] Creating all files list for directory ${PRODUCT_DIRECTORY} ..."
      find "$PRODUCT_DIRECTORY" 2>/dev/null -type f -print0 | xargs -0 -P $(nproc) -I {} sh -c '
        file="$1"
        echo "$file" >> "${tmpdir}/file_list"
        ' sh {}
        echo "Total files added to the list of files: $(wc -l < "${tmpdir}/file_list")"
    fi
    # Формируем отсортированный список исполняемых файлов (+ оставляем только уникальные строки), дописываем все найденные исполняемые файлы в текущей папке в общий список исполняемы файлов продукта (файл $REFERENCE_FILE_LIST_PATH)
    #cat ${tmpdir}/file_list | sort | uniq >> $REFERENCE_FILE_LIST_PATH (такой вариант перестал работать с какого-то момента)
    cat ${tmpdir}/file_list | sort | uniq > ${tmpdir}/file_list.tmp
    mv ${tmpdir}/file_list.tmp $REFERENCE_FILE_LIST_PATH
    chmod a+rw $REFERENCE_FILE_LIST_PATH
  done
  # Удаляем временную директорию
  rm -rf $tmpdir
  # Пауза для удаления директории
  sleep 1
fi

# Проверяем, что существует файл со списком файлов для снятия КС
if [ ! -f $REFERENCE_FILE_LIST_PATH ]; then
  echo "Error: File with product files list ('$REFERENCE_FILE_LIST_PATH') not found. "
  exit
fi

# Считаем контрольные суммы указанными алгоритмами
# Если в опциях запуска задано использование утилиты 'ufix'
if [[ $USE_UFIX == true ]]; then
  ALGO='ufix'
  crc_report_filename="${PRODUCT_NAME}_${PRODUCT_VERSION}_${ALGO}.crc"
  echo "Calculating checksums with ${ALGO}..."
  mkdir -p ${OUTPUT_DIR}/${ALGO}
  chmod a+rw ${OUTPUT_DIR}/${ALGO}
  # Создаем отчет о файлах и их контрольных суммах с использованием утилиты 'ufix'
  "${UFIX_PATH}" -e $REFERENCE_FILE_LIST_PATH > ${OUTPUT_DIR}/${ALGO}/${crc_report_filename}
  # Добавляем права на чтение и запись для файла с контрольными суммами для всех пользователей
  chmod a+rw ${OUTPUT_DIR}/${ALGO}/${crc_report_filename}
  echo "CRC report (${ALGO}) is written to '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}'"

  REFERENCE_CRC_PATH="${REFERENCE_DIR}/${ALGO}/${PRODUCT_NAME}_${PRODUCT_VERSION}_${ALGO}_reference.crc"
  # Если задана опция генерации эталонных значений, то копируем файл с посчитанными КС в папку с эталонами
  if [[ $GENERATE_REFERENCES == true ]]; then
    echo "[GENERATE_REFERENCES == true] Copying current CRC from results (${OUTPUT_DIR}/${ALGO}/${crc_report_filename}) to the reference dir ($REFERENCE_CRC_PATH)"
    mkdir -p "${REFERENCE_DIR}/${ALGO}" && cp -r ${OUTPUT_DIR}/${ALGO}/${crc_report_filename} $REFERENCE_CRC_PATH
    chmod a+rw $REFERENCE_CRC_PATH
  else
    # Если опция генерации эталонных значений не задана, то сравниваем полученные значения с эталонными
    if [ -f ${REFERENCE_CRC_PATH} ]; then
      if diff -q "${OUTPUT_DIR}/${ALGO}/${crc_report_filename}" "$REFERENCE_CRC_PATH" >/dev/null; then
        echo "Success: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' is equal to the reference file '$REFERENCE_CRC_PATH'"
      else
        echo "Warning: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' differs from the reference file '$REFERENCE_CRC_PATH'"
      fi
    fi
  fi
  # Удаляем проект ufix
  rm -rf "${REFERENCE_DIR}/${PRODUCT_NAME}_${PRODUCT_VERSION}.prj"
fi

# Если в опциях запуска задано использование утилиты 'sha256sum'
if [[ $USE_SHA256SUM == true ]]; then
  ALGO='sha256sum'
  crc_report_filename="${PRODUCT_NAME}_${PRODUCT_VERSION}_${ALGO}.crc"
  echo "Calculating checksums with ${ALGO}..."
  mkdir -p ${OUTPUT_DIR}/${ALGO}
  chmod a+rw ${OUTPUT_DIR}/${ALGO}
  # Сохраняем значение по умолчанию для переменной-разделителя полей 
  IFS_def=$IFS
  # Создаем отчет о файлах и их контрольных суммах с использованием утилиты 'sha256sum' (последовательная версия)
  while IFS= read -r file; do
    sha256sum "$file" >> ${OUTPUT_DIR}/${ALGO}/${crc_report_filename}; 
  done < "$REFERENCE_FILE_LIST_PATH"
  # Восстанавливаем значение по умолчанию для переменной-разделителя полей
  IFS=$IFS_def
  # Добавляем права на чтение и запись для файла с контрольными суммами для всех пользователей
  chmod a+rw ${OUTPUT_DIR}/${ALGO}/${crc_report_filename}
  echo "CRC report (${ALGO}) is written to '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}'"

  REFERENCE_CRC_PATH="${REFERENCE_DIR}/${ALGO}/${PRODUCT_NAME}_${PRODUCT_VERSION}_${ALGO}_reference.crc"
  # Если задана опция генерации эталонных значений, то копируем файл с посчитанными КС в папку с эталонами
  if [[ $GENERATE_REFERENCES == true ]]; then
    echo "[GENERATE_REFERENCES == true] Copying current CRC from results (${OUTPUT_DIR}/${ALGO}/${crc_report_filename}) to the reference dir ($REFERENCE_CRC_PATH)"
    mkdir -p "${REFERENCE_DIR}/${ALGO}" && cp -r ${OUTPUT_DIR}/${ALGO}/${crc_report_filename} $REFERENCE_CRC_PATH
    chmod a+rw $REFERENCE_CRC_PATH
  else
    # Если опция генерации эталонных значений не задана, то сравниваем полученные значения с эталонными
    if [ -f ${REFERENCE_CRC_PATH} ]; then
      if diff -q "${OUTPUT_DIR}/${ALGO}/${crc_report_filename}" "$REFERENCE_CRC_PATH" >/dev/null; then
        echo "Success: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' is equal to the reference file '$REFERENCE_CRC_PATH'"
      else
        echo "Warning: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' differs from the reference file '$REFERENCE_CRC_PATH'"
      fi
    fi
  fi
fi

# Если в опциях запуска задано использование утилиты 'gostsum'
if [[ $USE_GOSTSUM == true ]]; then
  ALGO='gostsum'
  crc_report_filename="${PRODUCT_NAME}_${PRODUCT_VERSION}_${ALGO}.crc"
  echo "Calculating checksums with ${ALGO}..."
  mkdir -p ${OUTPUT_DIR}/${ALGO}
  chmod a+rw ${OUTPUT_DIR}/${ALGO}
  # Сохраняем значение по умолчанию для переменной-разделителя полей 
  IFS_def=$IFS
  # Создаем отчет о файлах и их контрольных суммах с использованием утилиты 'gostsum' (последовательная версия)
  while IFS= read -r file; do
    gostsum "$file" >> ${OUTPUT_DIR}/${ALGO}/${crc_report_filename}; 
  done < "$REFERENCE_FILE_LIST_PATH"
  # Восстанавливаем значение по умолчанию для переменной-разделителя полей
  IFS=$IFS_def
  # Добавляем права на чтение и запись для файла с контрольными суммами для всех пользователей
  chmod a+rw ${OUTPUT_DIR}/${ALGO}/${crc_report_filename}
  echo "CRC report (${ALGO}) is written to '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}'"

  REFERENCE_CRC_PATH="${REFERENCE_DIR}/${ALGO}/${PRODUCT_NAME}_${PRODUCT_VERSION}_${ALGO}_reference.crc"
  # Если задана опция генерации эталонных значений, то копируем файл с посчитанными КС в папку с эталонами
  if [[ $GENERATE_REFERENCES == true ]]; then
    echo "[GENERATE_REFERENCES == true] Copying current CRC from results (${OUTPUT_DIR}/${ALGO}/${crc_report_filename}) to the reference dir ($REFERENCE_CRC_PATH)"
    mkdir -p "${REFERENCE_DIR}/${ALGO}" && cp -r ${OUTPUT_DIR}/${ALGO}/${crc_report_filename} $REFERENCE_CRC_PATH
    chmod a+rw $REFERENCE_CRC_PATH
  else
    # Если опция генерации эталонных значений не задана, то сравниваем полученные значения с эталонными
    if [ -f ${REFERENCE_CRC_PATH} ]; then
      if diff -q "${OUTPUT_DIR}/${ALGO}/${crc_report_filename}" "$REFERENCE_CRC_PATH" >/dev/null; then
        echo "Success: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' is equal to the reference file '$REFERENCE_CRC_PATH'"
      else
        echo "Warning: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' differs from the reference file '$REFERENCE_CRC_PATH'"
      fi
    fi
  fi
fi
# Удаляем временную директорию
rm -rf $tmpdir
# Пауза для удаления директории
sleep 1

echo "CRC calculation is done, results are in '$OUTPUT_DIR'"
# Восстанавливаем исходную локаль
LANG=$LANG_BACKUP
