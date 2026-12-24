#!/bin/bash

#set -x

# Резервируем текущую локаль
LANG_BACKUP=$LANG
# Устанавливаем локаль en_US.UTF-8 (для корректной работы сигнатур исполняемых файлов)
LANG=en_US.UTF-8

# Задаем значения по умолчанию для переменных
OUTPUT_DIR="./crc_calc_docker_results"
REFERENCE_DIR="./reference"
METHOD="cp"
UFIX_PATH="./ufix"
USE_UFIX=false
USE_SHA256SUM=true
USE_GOSTSUM=true
ADD_MISSED_REFERENCES=false
IMAGES_LIST_FILENAME="product_images.list"
tmpdir="./tmpdir"
export file_list="${tmpdir}/file_list"


display_usage() { 
	cat << EOF
Usage: $(basename $0) [OPTIONS]

Options:
  -a, --algorithms algo1[,algo2,...]  Set crc algorithms (possible values: ufix, sha256sum, gostsum).
                                      Default value is 'gostsum,sha256sum'.
  -h, --help                          Display this help message.
  -m|--method [cp|export]             Method for data extraction ("docker export" or "docker cp") (optional).
                                      Default value is 'cp'
  -r, --reference-dir PATH            Path to directory with reference data for CRC calculation.
                                      Default value is '$REFERENCE_DIR'.
  -u, --ufix_path PATH                Path to "ufix" executable.
                                      Default path to ufix is '$UFIX_PATH'
  -o, --output_dir PATH               Path to directory where to save the results (optional). Results are stored in the directory "./results" by default.
  --registry_address                  Manual setting of the registry address (optional).
  --add-missed-references             Add missed reference files (filelists and CRC files) to the directory with reference data

Prerequisites: 
  - 'file' utility. To install, run: 'sudo apt install binutils'
  - 'gostsum' utility (if using the 'gostsum' algorithm). To install, run: 'sudo apt install gostsum'
  - 'sha256sum' utility (if using the 'sha256sum' algorithm). To install, run: 'sudo apt install coreutils'
  - 'ufix' utility (a commercial tool used for calculating checksums for software certified by FSTEC of Russia)
  - 'xargs' utility. To install, run: 'sudo apt install xargs'

Notes: 
  - File '$IMAGES_LIST_FILENAME' in the directory with reference data must always been present. 
    The file must be generated manually during the certification process. 
    The file contains a list of docker images of the product in the following format: '[REGISTRY/]IMAGE_NAME[:TAG]'. Parts "[REGISTRY/]" and "[:TAG]" are optional.
    The command to create a list in the specified format: 'docker images --format "{{.Repository}}:{{.Tag}}"'

Examples:
  Run with algorigthms 'gostsum' and 'sha256sum' (other options will be set to their default values):
    [sudo] $(basename $0) -a gostsum,sha256sum -r /path/to/the/reference/dir
EOF
}

#Парсим аргументы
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
      shift 2 #past argument and value
      ;;
    -m|--method)
      if [[ $2 = "cp" ]]; then
        METHOD="cp"
      elif [[ $2 = "export" ]]; then
        METHOD="export"
      else
        echo "Error: Unknown extraction method \"$2\". Possible options for parameter \"-m|--method\": \"export\" or \"cp\""
        display_usage
        exit 1
      fi
      shift 2 # past argument and value
      ;;
    -r|--reference-dir)
      REFERENCE_DIR="$2"
      shift 2 # past argument and value
      ;;
    -o|--output_dir)
      OUTPUT_DIR="$2/crc_calc_docker_results"
      shift 2 # past argument and value
      ;;
    -u|--ufix_path)
      UFIX_PATH="$2"
      shift 2 # past argument and value
      ;;
    ---registry_address)
      REGISTRY_ADDRESS="$2"
      shift 2 # past argument and value
      ;;
    --add-missed-references)
      ADD_MISSED_REFERENCES=true
      shift # past argument
      ;;
    -h|--help)
	    display_usage
	    exit 0
	  ;;
    -*|--*)
      echo "Unknown option $1"
      display_usage
      exit 1
      ;;
  esac
done

# Блок проверки ошибок

# Проверяем, что у пользователя, от имени которого запущен скрипт, достаточно прав для выполнения команд в docker 
if [[ $(id -u) -ne 0 && ! $(id -Gn | grep -qw "docker") ]]; then
  echo "The script does not have the necessary permissions to run Docker commands. Please try running the script with sudo privileges."
  exit 1
fi

# Проверяем, что задан хотя бы 1 алгоритм снятия КС
if [ $USE_UFIX == false ] && [ $USE_SHA256SUM == false ] && [ $USE_GOSTSUM == false ]; then
    echo "Error: At least 1 CRC algorithm must be set"
    display_usage
    exit 1
fi

# Проверяем, что передан корректный путь к ufix (если задано использование ufix)
if [[ $USE_UFIX == true ]]; then
  if [ -z $UFIX_PATH ] || [ ! -f $UFIX_PATH ]; then
    echo "Error: The path to the ufix executable has not been set or the path is incorrect"
    display_usage
    exit 1
  fi
fi

# Проверяем, что в системе установлен sha256sum (если задано использование sha256sum)
if [[ $USE_SHA256SUM == true ]]; then
  if ! command -v sha256sum &> /dev/null; then
    echo "Error: sha256sum not found. Try \`sudo apt install coreutils\`"
    display_usage
    exit 1
  fi
fi

# Проверяем, что в системе установлен gostsum (если задано использование gostsum)
if [[ $USE_GOSTSUM == true ]]; then
  if ! command -v gostsum &> /dev/null; then
    echo "Error: gostsum not found. Try \`sudo apt install gostsum\`"
    display_usage
    exit 1
  fi
fi

# Если установлен режим дополнения эталонов, проверяем, что в системе установлен file
if [[ $ADD_MISSED_REFERENCES == true ]]; then
  if ! command -v file &> /dev/null; then
      echo "Error: utility 'file' is not installed. Try \`sudo apt install binutils\`"
      exit 1
  fi
fi

# Если установлен режим дополнения эталонов, проверяем, что в системе установлен xargs
if [[ $ADD_MISSED_REFERENCES == true ]]; then
  if ! command -v xargs &> /dev/null; then
    echo "Error: utility 'xargs' is not installed. Try \`sudo apt install findutils\`"
    exit 1
  fi
fi

# Проверяем, что передан корректный путь к папке REFERENCE_DIR
if [ ! -d $REFERENCE_DIR ]; then
  echo "Error: The path to the reference dir has not been set or the path is incorrect"
  display_usage
  exit 1
fi

# Проверяем, что существует файл со списком имен образов контейнеров (всегда должен присутствовать)
if [ ! -f $REFERENCE_DIR/$IMAGES_LIST_FILENAME ]; then
  echo "Error: File with images list ('$REFERENCE_DIR/$IMAGES_LIST_FILENAME') not found."
  display_usage
  exit 1
fi

#Если адрес registry не задан явно, получаем адрес registry из названия образа контейнера
if [ -z $REGISTRY_ADDRESS ]; then
	REGISTRY_ADDRESS="$(docker ps --format "{{ .Image }}" | grep -m 1 -e ".*/$(cat "$REFERENCE_DIR/$IMAGES_LIST_FILENAME" | grep -m 1 '<REGISTRY_ADDRESS>' | sed "s/<REGISTRY_ADDRESS>\///g")" | cut -d '/' -f 1)"
fi

rm -rf $tmpdir $OUTPUT_DIR
mkdir -p $tmpdir $OUTPUT_DIR

for docker_image_name in $(cat "${REFERENCE_DIR}/${IMAGES_LIST_FILENAME}" | sed "s/<REGISTRY_ADDRESS>/$REGISTRY_ADDRESS/g"); do
	# Задаем "безопасную" версию имени образа контейнера для использования в именах фалов ("/", ":" и "." заменяются на "_")
  docker_image_name_filtered=$(echo "$docker_image_name" | tr "/:." "_")
  #В списке docker-образов ищем образы с именами из списка $IMAGES_LIST_FILENAME и, если такой образ есть, то присваиваем переменной $image_id IMAGE ID этого образа
	image_id=$(docker images --format "{{.ID}}" "$docker_image_name")
	#Если из одного образа создано больше 1 контейнера, то экспортированные контейнеры нумеруются от 1 до N
	container_number=1
	#В списке контейнеров ищем все контейнеры, созданные из образа с IMAGE ID, равным $image_id
	for container_id in $(docker ps --filter="ancestor=$image_id" --format "{{.ID}}"); do
		echo "Processing docker container \"$container_id\" (image: \"$docker_image_name\")"
		cur_container_exported_files_dir="${tmpdir}/cur_container_exported_files_dir"
		mkdir $cur_container_exported_files_dir

		#Копирование всех файлов контейнера (с использованием выбранного механизма). 'docker cp' быстрее работает и требует меньше памяти, но 'docker export' не включает содержимое маунтов в экспортируемую копию, что позволяет копирования избыточных данных с хоста
		echo "Exporting container data (method: '${METHOD}')"
    if [[ $METHOD = "cp" ]]; then
      #echo "[Debug] In CP section"
      docker cp ${container_id}:/ $cur_container_exported_files_dir
    else
      #echo "[Debug] In EXPORT section"
      docker export ${container_id} -o "${cur_container_exported_files_dir}.tar"
      echo "Extracting exported files..."
      tar -xf "${cur_container_exported_files_dir}.tar" -C $cur_container_exported_files_dir
      rm "${cur_container_exported_files_dir}.tar"
    fi

    #Задаем путь к файлу с референсным списком исполняемых файлов на основе имени образа 
    REFERENCE_FILE_LIST_PATH="${REFERENCE_DIR}/file_lists/${docker_image_name_filtered}.files"

    #Проверяем, есть ли в папке с референсами подходящий эталонный список файлов для текущего контейнера
    if [ -f $REFERENCE_FILE_LIST_PATH ];then
      # Если эталонный список файлов для текущего контейнера существует, то пишем информационное сообщение и переходим к расчету КС согласно эталонному списку файлов
      echo "Reference list of files for this container: $REFERENCE_FILE_LIST_PATH"
      #Добавляем конкретный путь к файлам проверяемого контейнера в файл со список для снятия КС
      cp $REFERENCE_FILE_LIST_PATH ${file_list}
    else
      if [[ $ADD_MISSED_REFERENCES == true ]]; then
        # Если эталонный список файлов для текущего контейнера отсутствует и задана опция дополнения эталонных данных (ADD_MISSED_REFERENCES), то формируем эталонный список файлов
        # Ищем исполняемые файлы среди файлов, экспортированных из контейнера (параллельная версия, без информации о прогрессе)
        echo "[ADD_MISSED_REFERENCES == true] Reference list of files for this container not found. Creating executables list..."
        find "$cur_container_exported_files_dir" -type f -print0 | xargs -0 -P $(nproc) -I {} sh -c '
          file="$1"
          executable_extension=$(echo $file | grep -E -i -h -o "\.(js|py|dll|sh|php|exe)$")
          if [ ! -z "$executable_extension" ]; then
            echo "$file" >> "$file_list"
          else 
            executable_signature=$(file $file | grep -o "executable")
            if [ ! -z "$executable_signature" ]; then
              echo "$file" >> "$file_list"
            fi
          fi' sh {}
        echo "Total files added the list of executable files: $(cat $file_list | wc -l)"

        # Формируем отсортированный список исполняемых файлов (+ оставляем только уникальные строки). Работает, только если сначала сохранять результаты в отдельный файл
        cat ${file_list} | sort | uniq > ${file_list}.tmp
        mv ${file_list}.tmp ${file_list}

        # Если нет директории file_lists - создаем ее
        mkdir -p "${REFERENCE_DIR}/file_lists"

        # Формируем эталонный список исполняемых файлов для текущего контейнера
        cp ${file_list} $REFERENCE_FILE_LIST_PATH
      else
        echo "Error: Reference list of files for this container not found"
        # Очищаем временную директорию
        rm -rf $tmpdir/*
        # Пауза для удаления директории
        sleep 1
        continue
      fi
    fi

		# Если в опциях запуска задано использование утилиты 'ufix'
		if [[ $USE_UFIX == true ]]; then
			# Создаем отчет о файлах и их контрольных суммах с использованием утилиты 'ufix'
      ALGO='ufix'
      echo "Calculating checksums with ${ALGO}..."
      crc_report_filename="${docker_image_name_filtered}_${container_number}_${ALGO}.crc"
		  mkdir -p ${OUTPUT_DIR}/${ALGO}
		  "${UFIX_PATH}" -e "$file_list" > ${OUTPUT_DIR}/${ALGO}/${crc_report_filename}
		  #Замена "./tmpdir/${cur_container_exported_files_dir}" на "[container_from_image: <имя_образа>]" внутри отчета с КС     [OLD] - скорее мешает
		  #sed -i "s/$(echo ${cur_container_exported_files_dir} | sed 's/\./\\\./g' | sed 's/\//\\\//g')/\[container_from_image: $(echo ${docker_image_name} | sed 's/\./\\\./g' | sed 's/\//\\\//g')\] /g" ${OUTPUT_DIR}/${ALGO}/${crc_report_filename}
		  echo "CRC report (${ALGO}) is written to '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}'"

      REFERENCE_CRC_PATH="${REFERENCE_DIR}/${ALGO}/${docker_image_name_filtered}_${ALGO}_reference.crc"
      #Проверяем, существует ли референсный файл с КС для текущего контейнера
      if [ -f $REFERENCE_CRC_PATH ]; then
        # Проверка условия, отличается ли файл с КС текущего контейнера от файла с эталонными КС
        if diff -q "${OUTPUT_DIR}/${ALGO}/${crc_report_filename}" "$REFERENCE_CRC_PATH" >/dev/null; then
          echo "Success: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' is equal to the reference file '$REFERENCE_CRC_PATH'"
        else
          echo "Warning: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' differs from the reference file '$REFERENCE_CRC_PATH'"
        fi
      else
        if [[ $ADD_MISSED_REFERENCES == true ]]; then
          echo "[ADD_MISSED_REFERENCES == true] Reference CRC file not found, copying current CRC from results (${OUTPUT_DIR}/${ALGO}/${crc_report_filename}) to the reference dir ($REFERENCE_CRC_PATH)"
          # Если референсный файл с КС отсутствует, и задана опция дополнения эталонных данных, то копируем файл с посчитанными КС в папку с эталонами
          mkdir -p "${REFERENCE_DIR}/${ALGO}" && cp -r ${OUTPUT_DIR}/${ALGO}/${crc_report_filename} $REFERENCE_CRC_PATH
          chmod a+rw $REFERENCE_CRC_PATH
        else
          echo "Error: Reference CRC file not found"
        fi
      fi
		fi

		# Если в опциях запуска задано использование утилиты 'sha256sum'
		if [[ $USE_SHA256SUM == true ]]; then
      # Создаем отчет о файлах и их контрольных суммах с использованием утилиты 'sha256sum'
      ALGO='sha256sum'
      echo "Calculating checksums with ${ALGO}..."
      crc_report_filename=${docker_image_name_filtered}_${container_number}_${ALGO}.crc
      mkdir -p ${OUTPUT_DIR}/${ALGO}
      # Сохраняем значение по умолчанию для переменной-разделителя полей 
      IFS_def=$IFS
      while IFS= read -r file; do
        sha256sum "$file" >> ${OUTPUT_DIR}/${ALGO}/${crc_report_filename};
      done < ${file_list}
      # Восстанавливаем значение по умолчанию для переменной-разделителя полей
      IFS=$IFS_def
      #Замена "./tmpdir/${cur_container_exported_files_dir}" на "[container_from_image: <имя_образа>]" внутри отчета с КС     [OLD] - скорее мешает
		  #sed -i "s/$(echo ${cur_container_exported_files_dir} | sed 's/\./\\\./g' | sed 's/\//\\\//g')/\[container_from_image: $(echo ${docker_image_name} | sed 's/\./\\\./g' | sed 's/\//\\\//g')\] /g" ${OUTPUT_DIR}/${ALGO}/${crc_report_filename}
		  echo "CRC report (${ALGO}) is written to '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}'"

      REFERENCE_CRC_PATH="${REFERENCE_DIR}/${ALGO}/${docker_image_name_filtered}_${ALGO}_reference.crc"
      #Проверяем, существует ли референсный файл с КС для текущего контейнера
      if [ -f $REFERENCE_CRC_PATH ]; then
        # Проверка условия, отличается ли файл с КС текущего контейнера от файла с эталонными КС
        if diff -q "${OUTPUT_DIR}/${ALGO}/${crc_report_filename}" "$REFERENCE_CRC_PATH" >/dev/null; then
          echo "Success: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' is equal to the reference file '$REFERENCE_CRC_PATH'"
        else
          echo "Warning: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' differs from the reference file '$REFERENCE_CRC_PATH'"
        fi
      else
        if [[ $ADD_MISSED_REFERENCES == true ]]; then
          echo "[ADD_MISSED_REFERENCES == true] Reference CRC file not found, copying current CRC from results (${OUTPUT_DIR}/${ALGO}/${crc_report_filename}) to the reference dir ($REFERENCE_CRC_PATH)"
          # Если референсный файл с КС отсутствует, и задана опция дополнения эталонных данных, то копируем файл с посчитанными КС в папку с эталонами
          mkdir -p "${REFERENCE_DIR}/${ALGO}" && cp -r ${OUTPUT_DIR}/${ALGO}/${crc_report_filename} $REFERENCE_CRC_PATH
          chmod a+rw $REFERENCE_CRC_PATH
        else
          echo "Error: Reference CRC file not found"
        fi
      fi
		fi

		# Если в опциях запуска задано использование утилиты 'gostsum'
		if [[ $USE_GOSTSUM == true ]]; then
      # Создаем отчет о файлах и их контрольных суммах с использованием утилиты 'gostsum'
      ALGO='gostsum'
      echo "Calculating checksums with ${ALGO}..."
      crc_report_filename="${docker_image_name_filtered}_${container_number}_${ALGO}.crc"
      mkdir -p ${OUTPUT_DIR}/${ALGO}
      # Сохраняем значение по умолчанию для переменной-разделителя полей 
      IFS_def=$IFS
      while IFS= read -r file; do
        gostsum "$file" >> ${OUTPUT_DIR}/${ALGO}/${crc_report_filename};
      done < ${file_list}
      # Восстанавливаем значение по умолчанию для переменной-разделителя полей
      IFS=$IFS_def
      #Замена "./tmpdir/${cur_container_exported_files_dir}" на "[container_from_image: <имя_образа>]" внутри отчета с КС      [OLD] - скорее мешает
		  #sed -i "s/$(echo ${cur_container_exported_files_dir} | sed 's/\./\\\./g' | sed 's/\//\\\//g')/\[container_from_image: $(echo ${docker_image_name} | sed 's/\./\\\./g' | sed 's/\//\\\//g')\] /g" ${OUTPUT_DIR}/${ALGO}/${crc_report_filename}
		  echo "CRC report (${ALGO}) is written to '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}'"

      REFERENCE_CRC_PATH="${REFERENCE_DIR}/${ALGO}/${docker_image_name_filtered}_${ALGO}_reference.crc"
      #Проверяем, существует ли референсный файл с КС для текущего контейнера
      if [ -f $REFERENCE_CRC_PATH ]; then
        # Проверка условия, отличается ли файл с КС текущего контейнера от файла с эталонными КС
        if diff -q "${OUTPUT_DIR}/${ALGO}/${crc_report_filename}" "$REFERENCE_CRC_PATH" >/dev/null; then
          echo "Success: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' is equal to the reference file '$REFERENCE_CRC_PATH'"
        else
          echo "Warning: File '${OUTPUT_DIR}/${ALGO}/${crc_report_filename}' differs from the reference file '$REFERENCE_CRC_PATH'"
        fi
      else
        if [[ $ADD_MISSED_REFERENCES == true ]]; then
          echo "[ADD_MISSED_REFERENCES == true] Reference CRC file not found, copying current CRC from results (${OUTPUT_DIR}/${ALGO}/${crc_report_filename}) to the reference dir ($REFERENCE_CRC_PATH)"
          # Если референсный файл с КС отсутствует, и задана опция дополнения эталонных данных, то копируем файл с посчитанными КС в папку с эталонами
          mkdir -p "${REFERENCE_DIR}/${ALGO}" && cp -r ${OUTPUT_DIR}/${ALGO}/${crc_report_filename} $REFERENCE_CRC_PATH
          chmod a+rw $REFERENCE_CRC_PATH
        else
          echo "Error: Reference CRC file not found"
        fi
      fi
	  fi

    #Очищаем содержимое временной папки (экспортированные файлы из контейнера, список исполняемых файлов, проект *.prj от ufix) после расчета КС всеми заданными алгоритмами
    rm -rf $tmpdir/*
    # Пауза для удаления директории
    sleep 1

		container_number=$((container_number+1))
	done
	#Если не найдено запущенных контейнеров из указанного образа, выходим из цикла
	if [ -z $container_id ]; then
		echo "Error: There are no running containers created from the image \"$docker_image_name\""
	fi
done

rm -rf $tmpdir
# Если скрипт был запущен через sudo, то выдаем всем пользователям права на доступ к файлам с результатами
chmod -R a+rw ${OUTPUT_DIR} ${REFERENCE_DIR}
echo "CRC calculation is done, results are in '$OUTPUT_DIR'"
# Восстанавливаем исходную локаль
LANG=$LANG_BACKUP
